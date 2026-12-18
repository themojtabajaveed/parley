"""DocsDue Voice: the voice layer (relay, tools, ledger) for DocsDue. Synthetic data only."""

__version__ = "0.1.0"


def main() -> None:
    """Console entry point: run the relay on loopback."""
    import uvicorn

    from docsdue_voice.config import Settings

    settings = Settings()
    uvicorn.run(
        "docsdue_voice.app:create_app_from_env",
        factory=True,
        host=settings.host,
        port=settings.port,
    )
