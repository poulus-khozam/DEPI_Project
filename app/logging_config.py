import logging


def setup_logging() -> None:
    logging.basicConfig(
        format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO
    )
    # httpx يطبع روابط تليجرام الكاملة (وفيها التوكن) في مستوى INFO
    logging.getLogger("httpx").setLevel(logging.WARNING)
