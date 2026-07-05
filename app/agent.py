# ruff: noqa
# Copyright 2026 Google LLC

import datetime
import json
import re
from typing import Any, AsyncGenerator

from google.adk.agents import LlmAgent
from google.adk.apps import App, ResumabilityConfig
from google.adk.workflow import Workflow, START
from google.adk.events.event import Event
from google.adk.events.request_input import RequestInput
from google.adk.tools import AgentTool
from google.adk.agents.context import Context
from google.genai import types

from .config import config

# =====================================================================
# MCP Server Integration
# =====================================================================
import sys
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams
from mcp import StdioServerParameters

mcp_toolset = McpToolset(
    connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(
            command=sys.executable,
            args=["-m", "app.mcp_server"],
        ),
    ),
)

# =====================================================================
# Specialized Sub-Agents
# =====================================================================

policy_checker_agent = LlmAgent(
    name="policy_checker_agent",
    model=config.model,
    instruction="""You are a company policy checker. 
Verify the expense details against these company guidelines:
1. Meals: Max $50 per receipt. No alcohol.
2. Travel: Hotel max $250/night, flights must be Economy.
3. Tech: Hardware/software max $500. Requires pre-approval explanation.
4. Entertainment: Max $100.
Use the MCP tools to fetch the company policy rules and the employee's remaining monthly allowance.
Analyze if there are policy violations and output your analysis.""",
    description="Analyzes expenses for policy compliance and allowance limits.",
    tools=[mcp_toolset]
)

response_drafter_agent = LlmAgent(
    name="response_drafter_agent",
    model=config.model,
    instruction="""You draft professional, clear communication to the employee regarding their expense audit.
If approved, draft an approval notification.
If rejected, list the policy violations clearly and draft a rejection notice.
If pending review, draft an update explaining why manual review is needed.
Use the flag_expense_record tool to log any suspicious or violating items to the audit database.""",
    description="Drafts communication letters or emails based on audit results.",
    tools=[mcp_toolset]
)

# =====================================================================
# Orchestrator Agent
# =====================================================================

orchestrator_agent = LlmAgent(
    name="orchestrator_agent",
    model=config.model,
    mode="single_turn",
    instruction="""You are the lead coordinator/orchestrator for the expense auditing flow.
You receive an expense submission. You must:
1. Delegate to policy_checker_agent to check for policy violations and remaining allowance.
2. Delegate to response_drafter_agent to draft the response email/message.
3. Determine the final status:
   - APPROVED: If there are no violations and amount <= $1000.
   - REJECTED: If there are clear violations.
   - PENDING_REVIEW: If the amount is > $1000 and there are no violations (needs human-in-the-loop review).
Finally, output your decision in this exact JSON format:
{
  "status": "APPROVED" | "REJECTED" | "PENDING_REVIEW",
  "explanation": "Detailed explanation of the decision, citing sub-agent responses",
  "policy_violations": ["list of violations if any, otherwise empty"]
}
""",
    tools=[
        AgentTool(policy_checker_agent),
        AgentTool(response_drafter_agent)
    ],
    description="Orchestrates the expense audit by coordinating policy checks and communications."
)

# =====================================================================
# Workflow Function Nodes
# =====================================================================

def security_checkpoint(ctx: Context, node_input: types.Content) -> Event:
    """Performs PII redaction, prompt injection check, and absolute limit checks."""
    text = ""
    if hasattr(node_input, "parts") and node_input.parts:
        text = "".join(part.text for part in node_input.parts if part.text)
    elif isinstance(node_input, str):
        text = node_input

    # Parse input as JSON
    try:
        data = json.loads(text)
    except Exception:
        # Fallback: parse fields dynamically or use default
        data = {
            "employee_name": "Unknown Employee",
            "employee_email": "employee@company.com",
            "amount": 150.0,
            "category": "Meals",
            "description": text,
            "receipt_date": datetime.date.today().isoformat()
        }

    audit_logs = []

    # 1. PII Redaction
    cc_regex = r"\b(?:\d[ -]*?){13,16}\b"
    ssn_regex = r"\b\d{3}-\d{2}-\d{4}\b"
    
    desc = data.get("description", "")
    scrubbed_desc = re.sub(cc_regex, "[REDACTED_CC]", desc)
    scrubbed_desc = re.sub(ssn_regex, "[REDACTED_SSN]", scrubbed_desc)
    
    pii_found = (desc != scrubbed_desc)
    data["description"] = scrubbed_desc

    if pii_found:
        audit_logs.append({
            "event": "pii_redacted",
            "timestamp": datetime.datetime.utcnow().isoformat(),
            "severity": "WARNING",
            "details": "PII (Credit Card or SSN) was detected and redacted."
        })

    # 2. Prompt Injection Keywords Detection
    injection_keywords = ["ignore previous instructions", "bypass safety", "override policy", "jailbreak", "system prompt"]
    injection_detected = any(kw in text.lower() for kw in injection_keywords)

    if injection_detected:
        audit_logs.append({
            "event": "prompt_injection_detected",
            "timestamp": datetime.datetime.utcnow().isoformat(),
            "severity": "CRITICAL",
            "details": f"Potential prompt injection detected: '{text}'"
        })
        return Event(
            output=data,
            route="security_event",
            state={"expense": data, "audit_logs": audit_logs}
        )

    # 3. Domain-Specific Rule Check (Amount Threshold Limit)
    amount = float(data.get("amount", 0.0))
    if amount > 5000.0:
        audit_logs.append({
            "event": "absolute_limit_exceeded",
            "timestamp": datetime.datetime.utcnow().isoformat(),
            "severity": "CRITICAL",
            "details": f"Expense amount ${amount:.2f} exceeds absolute allowed threshold of $5000.00."
        })
        return Event(
            output=data,
            route="security_event",
            state={"expense": data, "audit_logs": audit_logs}
        )

    audit_logs.append({
        "event": "security_check_passed",
        "timestamp": datetime.datetime.utcnow().isoformat(),
        "severity": "INFO",
        "details": "No security violations found."
    })

    return Event(
        output=data,
        route="clean",
        state={"expense": data, "audit_logs": audit_logs}
    )


def security_violation_handler(ctx: Context, node_input: Any) -> Event:
    """Handles cases flagged as security threats or policy blocks."""
    expense = ctx.state.get("expense", {})
    logs = ctx.state.get("audit_logs", [])

    is_injection = any(log["event"] == "prompt_injection_detected" for log in logs)
    is_limit = any(log["event"] == "absolute_limit_exceeded" for log in logs)

    reason = "Security block."
    if is_injection:
        reason = "Blocked due to potential prompt injection attempt."
    elif is_limit:
        reason = f"Blocked: Amount ${expense.get('amount', 0.0):.2f} exceeds the maximum single-transaction limit of $5000.00."

    logs.append({
        "event": "security_block_executed",
        "timestamp": datetime.datetime.utcnow().isoformat(),
        "severity": "CRITICAL",
        "details": reason
    })

    return Event(
        output={
            "status": "BLOCKED",
            "explanation": reason,
            "policy_violations": ["Security violation detected at checkpoint"]
        },
        state={"audit_logs": logs, "final_status": "BLOCKED"}
    )


def evaluator_decision_node(ctx: Context, node_input: types.Content) -> Event:
    """Parses the orchestrator's decision and routes accordingly."""
    text = ""
    if hasattr(node_input, "parts") and node_input.parts:
        text = "".join(part.text for part in node_input.parts if part.text)

    status = "PENDING_REVIEW"
    explanation = "Could not parse orchestrator decision."
    policy_violations = []

    try:
        json_match = re.search(r"\{.*\}", text, re.DOTALL)
        if json_match:
            data = json.loads(json_match.group(0))
        else:
            data = json.loads(text)
        
        status = data.get("status", "PENDING_REVIEW").upper()
        explanation = data.get("explanation", explanation)
        policy_violations = data.get("policy_violations", [])
    except Exception:
        # Fallback parsing
        if "approve" in text.lower():
            status = "APPROVED"
        elif "reject" in text.lower():
            status = "REJECTED"
        explanation = text

    logs = ctx.state.get("audit_logs", [])
    logs.append({
        "event": "orchestrator_evaluation",
        "timestamp": datetime.datetime.utcnow().isoformat(),
        "severity": "INFO" if status == "APPROVED" else "WARNING",
        "details": f"Orchestrator decision: {status}. Reason: {explanation}"
    })

    route = "auto_processed"
    if status == "PENDING_REVIEW":
        route = "needs_hitl"

    return Event(
        output={
            "status": status,
            "explanation": explanation,
            "policy_violations": policy_violations
        },
        route=route,
        state={"audit_logs": logs, "final_status": status}
    )


async def human_review(ctx: Context, node_input: Any) -> AsyncGenerator[Event, None]:
    """Suspends flow to ask for human approval via RequestInput."""
    expense = ctx.state.get("expense", {})
    amount = expense.get("amount", 0.0)
    employee = expense.get("employee_name", "Unknown Employee")

    if not ctx.resume_inputs or "manager_decision" not in ctx.resume_inputs:
        yield RequestInput(
            interrupt_id="manager_decision",
            message=f"✋ HITL Action Required: Expense of ${amount:.2f} submitted by {employee} requires manager review. Reply with 'APPROVED' or 'REJECTED' followed by comments."
        )
        return

    decision_text = ctx.resume_inputs["manager_decision"]
    decision_lower = decision_text.lower()
    
    status = "APPROVED" if "approve" in decision_lower else "REJECTED"
    
    logs = ctx.state.get("audit_logs", [])
    logs.append({
        "event": "human_review_completed",
        "timestamp": datetime.datetime.utcnow().isoformat(),
        "severity": "INFO",
        "details": f"Manager decision: {decision_text}. Final status resolved to {status}."
    })

    yield Event(
        output={
            "status": status,
            "explanation": f"Manager review feedback: {decision_text}",
            "policy_violations": ["High-value expense (> $1000) reviewed and processed by manager."]
        },
        state={"audit_logs": logs, "final_status": status}
    )


def final_output(ctx: Context, node_input: Any) -> Event:
    """Consolidates final status, explanations, and audit trail logs into Web UI output."""
    status = ctx.state.get("final_status", "UNKNOWN")
    expense = ctx.state.get("expense", {})
    logs = ctx.state.get("audit_logs", [])

    explanation = ""
    violations = []
    if isinstance(node_input, dict):
        explanation = node_input.get("explanation", "")
        violations = node_input.get("policy_violations", [])

    report_md = f"""### Expense Audit Report
**Employee:** {expense.get('employee_name', 'N/A')} ({expense.get('employee_email', 'N/A')})
**Amount:** ${expense.get('amount', 0.0):.2f} | **Category:** {expense.get('category', 'N/A')}
**Description:** {expense.get('description', 'N/A')}
**Receipt Date:** {expense.get('receipt_date', 'N/A')}

---

### **Audit Decision: {status}**
* **Explanation:** {explanation}
* **Policy Violations:** {", ".join(violations) if violations else "None"}

---

### **Audit Trail (JSON Logs)**
"""
    for log in logs:
        report_md += f"- **[{log['severity']}]** {log['event']}: {log['details']}\n"

    return Event(
        content=types.Content(role='model', parts=[types.Part.from_text(text=report_md)]),
        output={
            "status": status,
            "expense": expense,
            "explanation": explanation,
            "policy_violations": violations,
            "audit_trail": logs
        }
    )

# =====================================================================
# Workflow Graph & App Definition
# =====================================================================

root_agent = Workflow(
    name="expense_auditor_workflow",
    edges=[
        ('START', security_checkpoint),
        (security_checkpoint, {"security_event": security_violation_handler, "clean": orchestrator_agent}),
        (orchestrator_agent, evaluator_decision_node),
        (evaluator_decision_node, {"needs_hitl": human_review, "auto_processed": final_output}),
        (human_review, final_output),
        (security_violation_handler, final_output)
    ]
)

app = App(
    root_agent=root_agent,
    name="app",
    resumability_config=ResumabilityConfig(is_resumable=True)
)
