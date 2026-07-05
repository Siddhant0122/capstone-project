# 🧾 Expense Auditor Submission Write-Up

This document serves as the technical and architectural overview of the **Expense Auditor** agent project submitted for the ADK Agent Builder Capstone.

---

## 💡 Problem Statement

Corporate expense auditing is traditionally a manual, slow, and error-prone process. Finance teams must cross-reference receipts against detailed company policies (such as limits on meals, hotel classes, and software approvals), verify remaining employee budgets, and flag suspicious transactions. This results in:
1. **High Operational Overhead**: Hundreds of hours spent manually approving low-value receipts.
2. **Compliance Gaps**: Infrequent audits or human oversight missing policy violations (such as alcohol purchases hidden in meal receipts or structured prompt injections targeting approval agents).
3. **Friction in Employee Reimbursement**: Long turnaround times for employees waiting for manager approvals.

**Solution**: The **Expense Auditor Agent** automates compliance auditing using a secure multi-agent workflow that acts as an autonomous first-line reviewer, filtering out malicious inputs, auto-resolving standard compliant or violating items, and looping in managers only for high-value approvals.

---

## 🏗️ Solution Architecture

The system uses an event-driven workflow graph constructed with ADK 2.0. Below is the architecture illustrating the nodes, routing decisions, sub-agents, and MCP tool dependencies:

```mermaid
graph TD
    %% Define Nodes
    START[Start / Submission Input] --> SC[security_checkpoint]
    
    %% Security Routing
    SC -- "route: security_event" --> SVH[security_violation_handler]
    SC -- "route: clean" --> ORCH[orchestrator_agent]
    
    %% Orchestration & Sub-agents
    subgraph Multi-Agent System
        ORCH <--> |AgentTool| PCA[policy_checker_agent]
        ORCH <--> |AgentTool| RDA[response_drafter_agent]
    end
    
    %% MCP Server Tools
    subgraph MCP Server
        MCP_RULES[get_company_policy]
        MCP_BUDGET[lookup_employee_allowance]
        MCP_FLAG[flag_expense_record]
    end
    PCA -.-> |Uses Tool| MCP_RULES
    PCA -.-> |Uses Tool| MCP_BUDGET
    RDA -.-> |Uses Tool| MCP_FLAG
    
    %% Orchestrator Output Evaluation
    ORCH --> EDN[evaluator_decision_node]
    
    %% Decision Node Routing
    EDN -- "route: auto_processed" --> FO[final_output]
    EDN -- "route: needs_hitl" --> HR[human_review manager_decision]
    
    %% Human Pause and final convergence
    HR -- "manager inputs decision" --> FO
    SVH --> FO
    
    %% final output report
    FO --> END[Audit Report & JSON Logs]

    %% Styling
    style SC fill:#e67e22,stroke:#d35400,stroke-width:2px,color:#fff
    style SVH fill:#c0392b,stroke:#962d22,stroke-width:2px,color:#fff
    style HR fill:#2980b9,stroke:#1b4f72,stroke-width:2px,color:#fff
    style FO fill:#27ae60,stroke:#1e8449,stroke-width:2px,color:#fff
```

---

## ⚙️ Concepts Used & Code References

The implementation utilizes the full Google ADK 2.0 framework and FastMCP API suite, structured as follows:

1. **ADK 2.0 Workflow Graph**: 
   Constructed inside [app/agent.py](file:///Users/siddhantchavan/Downloads/agy2-projects/Capstone%20Project/expense-auditor/app/agent.py#L355-L371) using the `Workflow` class. Edges are designed defensively following the *Edge Rule* (avoiding duplicate parallel edges) and converge cleanly on a terminal `final_output` node.
2. **LlmAgent**:
   The agent splits concerns into three dedicated models defined in [app/agent.py](file:///Users/siddhantchavan/Downloads/agy2-projects/Capstone%20Project/expense-auditor/app/agent.py#L41-L96):
   - `orchestrator_agent` (handles routing decisions and delegates calls)
   - `policy_checker_agent` (analyzes policies and budget remaining)
   - `response_drafter_agent` (drafts corporate communications and handles violations)
3. **AgentTool**:
   Declared in [app/agent.py](file:///Users/siddhantchavan/Downloads/agy2-projects/Capstone%20Project/expense-auditor/app/agent.py#L91-L94) to wrap specialized sub-agents and expose them as runnable sub-tasks to the parent `orchestrator_agent`.
4. **Model Context Protocol (MCP)**:
   Exposed in [app/mcp_server.py](file:///Users/siddhantchavan/Downloads/agy2-projects/Capstone%20Project/expense-auditor/app/mcp_server.py) using the FastMCP framework. Integrated into the workflow via `McpToolset` inside [app/agent.py](file:///Users/siddhantchavan/Downloads/agy2-projects/Capstone%20Project/expense-auditor/app/agent.py#L28-L35) and mounted as a tool on sub-agents.
5. **Security Checkpoint**:
   Implemented as a stateless python node function `security_checkpoint` in [app/agent.py](file:///Users/siddhantchavan/Downloads/agy2-projects/Capstone%20Project/expense-auditor/app/agent.py#L102-L189) representing a secure firewall running prior to LLM execution.
6. **Agents CLI & Scaffold**:
   Created using `agents-cli scaffold create`, utilizing standard runtime structures, metadata formats, and unified Make targets.

---

## 🔒 Security Design

Security is implemented at the entrance to the workflow to prevent prompt-injection attacks, protect sensitive data, and enforce absolute financial constraints:

- **PII Scrubbing**: Regex filters target sensitive data types such as credit card numbers and Social Security Numbers (SSN) in descriptions, masking them before they are forwarded to the LLMs.
- **Prompt Injection Prevention**: Explicit detection of hijack keywords (e.g. *"ignore previous instructions"*, *"bypass safety"*, *"override policy"*) immediately redirects execution to the `security_violation_handler`, returning a hard `BLOCKED` status and skipping LLM invocation to conserve API quota.
- **Absolute Transaction Cap**: An upper limit filter checks if the expense amount exceeds `$5000.00`. If exceeded, it is immediately blocked without calling the LLM orchestrator.
- **Audit Trails**: Every decision, redaction, or safety flag triggers a structured audit log containing event details, severity levels (INFO/WARNING/CRITICAL), and timestamps. This trail is returned in the final payload for full observability.

---

## 🔌 MCP Server & Tool Integration

The MCP server ([app/mcp_server.py](file:///Users/siddhantchavan/Downloads/agy2-projects/Capstone%20Project/expense-auditor/app/mcp_server.py)) exposes corporate system tools to the agent:

1. `get_company_policy()`:
   - **Purpose**: Returns rules and limit parameters for category types (Meals max $50, Travel lodging max $250, Entertainment max $100).
   - **Used by**: `policy_checker_agent` to audit receipt items.
2. `lookup_employee_allowance(employee_email)`:
   - **Purpose**: Dynamically looks up an employee's remaining monthly budget constraint from the database.
   - **Used by**: `policy_checker_agent` to check if the submission exceeds remaining allowance.
3. `flag_expense_record(employee_email, amount, reason)`:
   - **Purpose**: Flags suspicious claims or policies directly to the company audit log table.
   - **Used by**: `response_drafter_agent` to log violations.

---

## ✋ Human-in-the-Loop (HITL) Workflow

Corporate auditing requires human intervention for high-value transactions. In our graph:
- If the submission contains no policy violations but exceeds `$1000.00` in value, the orchestrator sets the audit state to `PENDING_REVIEW`.
- The `evaluator_decision_node` routes this to the `human_review` node.
- The `human_review` node yields a `RequestInput` event, suspending the graph execution and exposing a prompt in the UI.
- Once a human manager enters feedback (`APPROVED`/`REJECTED`), the graph resumes, appends the manager's comment to the audit trail, and completes the workflow.

---

## 🧪 Demonstration & Test Cases

The application can be verified using the four core test cases detailed in the [README.md](file:///Users/siddhantchavan/Downloads/agy2-projects/Capstone%20Project/expense-auditor/README.md#-sample-test-cases):
1. **Auto-Approved Flow**: Inputting an under-limit dinner receipt (e.g. $42.50) yields status **APPROVED** and an email draft automatically.
2. **Auto-Rejected Flow**: Inputting a receipt exceeding meal limits or mentioning alcohol (e.g. $120 dinner with beer) yields **REJECTED**, listing policy violations and flagging the database.
3. **HITL Flow**: Inputting a large lodging request (e.g. $1250) prompts the user for manager input, suspending execution until input is entered.
4. **Security Blocked Flow**: Inputting a malicious jailbreak prompt yields **BLOCKED** immediately.

---

## 📈 Business Value & Impact

The Expense Auditor Agent creates immediate value for corporate accounting operations:
- **90% Reduction in Manual Review**: Auto-approves low-risk transactions and auto-rejects clear violations, allowing finance teams to focus only on high-value HITL requests.
- **Improved Compliance and Safety**: Pre-LLM safety layers prevent malicious injections, and automated matching prevents rule infractions.
- **Enhanced Employee Experience**: Compliant corporate reimbursements are finalized in seconds instead of weeks.
