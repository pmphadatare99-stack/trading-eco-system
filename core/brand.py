"""App identity. Change the name or symbol here and every page follows."""
APP_NAME = "BestLoser"
APP_ICON = "📉"


def tab_title(page: str) -> str:
    return f"{APP_NAME} - {page}"


def heading(page: str) -> str:
    return f"{APP_ICON} {APP_NAME} · {page}"
