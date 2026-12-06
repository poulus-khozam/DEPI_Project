from app.bot.factory import run
from app.config import Settings
from app.container import build_container
from app.logging_config import setup_logging


def main() -> None:
    setup_logging()
    settings = Settings.from_env()
    run(build_container(settings))


if __name__ == "__main__":
    main()
