"""Exercise the Streamlit form against the live, freshly seeded CI stack."""

from pathlib import Path

from streamlit.testing.v1 import AppTest


def main() -> None:
    dashboard = Path(__file__).resolve().parents[1] / "dashboard.py"
    ui = AppTest.from_file(str(dashboard), default_timeout=45).run()
    assert not ui.exception and not ui.error, (ui.exception, ui.error)
    next(button for button in ui.button if button.label == "Resolve ticket").click().run()
    assert not ui.exception and not ui.error, (ui.exception, ui.error)
    ticket = ui.session_state["ticket"]
    assert ticket["status"] == "resolved"
    assert {call["name"] for call in ticket["tool_calls_json"]} == {
        "get_loan_summary",
        "get_emi_schedule",
    }


if __name__ == "__main__":
    main()
