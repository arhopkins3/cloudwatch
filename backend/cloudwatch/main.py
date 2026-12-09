"""FastAPI application: API under /api, the built dashboard at /."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.requests import Request

from . import __version__, config, db
from .api import router

app = FastAPI(title="CloudWatch", version=__version__, docs_url="/api/docs", openapi_url="/api/openapi.json")
db.init()
app.include_router(router)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


dist = config.frontend_dist()
if dist:
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str, request: Request):
        candidate = dist / path
        if path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(dist / "index.html")
else:
    @app.get("/", include_in_schema=False)
    def no_frontend():
        return JSONResponse({"message": "Frontend not built. Run `npm run build` in frontend/ or use the Vite dev server (npm run dev)."})


def run() -> None:
    import uvicorn
    uvicorn.run("cloudwatch.main:app", host=config.host(), port=config.port(), reload=False)


if __name__ == "__main__":
    run()
