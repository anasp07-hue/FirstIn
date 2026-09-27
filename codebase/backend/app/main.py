from fastapi import FastAPI

app = FastAPI(title="auto-job")


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check: the server is up and answering requests."""
    return {"status": "ok"}
