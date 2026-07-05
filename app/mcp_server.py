import datetime
import sys

from fastmcp import FastMCP

mcp = FastMCP("ExpenseAuditorServer")

@mcp.tool()
def get_company_policy() -> dict:
    """Returns the company's guidelines and limit policies for expense categories.

    Returns:
        dict: Policy parameters including maximum allowance values and restriction rules.
    """
    return {
        "Meals": {
            "max_limit": 50.0,
            "rules": "Receipt required. Alcohol is strictly forbidden."
        },
        "Travel": {
            "hotel_max_per_night": 250.0,
            "flight_class": "Economy only. Business class requires pre-authorization.",
            "rules": "Receipts required for all taxi, lodging, and transport charges."
        },
        "Tech": {
            "max_limit": 500.0,
            "rules": "Hardware or software purchases. Must provide business justification description."
        },
        "Entertainment": {
            "max_limit": 100.0,
            "rules": "Team bonding or client meetings only."
        }
    }

@mcp.tool()
def lookup_employee_allowance(employee_email: str) -> dict:
    """Retrieves the remaining monthly expense allowance (budget) for a specific employee.

    Args:
        employee_email: The corporate email address of the employee.

    Returns:
        dict: Containing the email, budget limit, and remaining budget amount.
    """
    email_lower = employee_email.lower()
    if "manager" in email_lower:
        allowance = 5000.0
    elif "employee" in email_lower:
        allowance = 450.0
    else:
        allowance = 250.0

    return {
        "employee_email": employee_email,
        "monthly_budget_limit": 1000.0 if "manager" not in email_lower else 10000.0,
        "remaining_allowance": allowance
    }

@mcp.tool()
def flag_expense_record(employee_email: str, amount: float, reason: str) -> dict:
    """Logs and flags a suspicious or policy-violating expense record in the audit database.

    Args:
        employee_email: Email address of the employee who submitted the expense.
        amount: The monetary value of the flagged expense.
        reason: Explanation/notes on why this expense is flagged.

    Returns:
        dict: Audit logging database record confirmation status.
    """
    print(f"DATABASE LOG: Flagging {employee_email} for ${amount:.2f}. Reason: {reason}", file=sys.stderr)
    return {
        "status": "success",
        "logged_to_audit_db": True,
        "flagged": True,
        "record_details": {
            "employee_email": employee_email,
            "amount": amount,
            "reason": reason,
            "flagged_at": datetime.datetime.utcnow().isoformat()
        }
    }

if __name__ == "__main__":
    mcp.run()
