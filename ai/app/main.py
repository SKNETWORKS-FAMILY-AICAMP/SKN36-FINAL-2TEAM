from fastapi import FastAPI

app = FastAPI(
    title="Escape Home AI API",
    description="본가탈출 AI 모델 서비스",
    version="0.1.0",
)


@app.get("/health")
def health_check():
    return {
        "status": "ok",
        "service": "escape-home-ai",
    }