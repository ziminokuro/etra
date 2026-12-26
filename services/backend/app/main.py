import logging
import os
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import APIKeyHeader
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import config
from .router import engine, status_dict

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("library.api")


api_key_header = APIKeyHeader(name="X-API-Key", scheme_name="ApiKeyAuth", auto_error=False)


def check_api_key(x_api_key: str | None = Depends(api_key_header)):
    if not x_api_key or not secrets.compare_digest(x_api_key.encode(), config.API_KEY.encode()):
        raise HTTPException(status_code=401, detail="invalid or missing X-API-Key")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("starting english-library-api")
    yield
    logger.info("shutdown")


app = FastAPI(
    title="English Library API",
    version="0.1.0",
    description="本地离线英语文库：查询词典(ECDICT)、翻译(opus-mt 英→中)、语音识别(faster-whisper)",
    lifespan=lifespan,
    # 仅提供 API 和机器可读的接口描述，调试界面由外部工具提供。
    docs_url=None,
    redoc_url=None,
)


@app.exception_handler(config.MissingResource)
def missing_resource(_: Request, exc: config.MissingResource):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


_origins = [value.strip() for value in os.environ.get("LIBRARY_CORS_ORIGINS", "").split(",") if value.strip()]
if _origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["X-API-Key", "Content-Type"],
    )


class TranslateRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=200_000, description="待翻译/查询的英文文本")
    mode: str = Field("auto", pattern="^(auto|dict|model)$", description="auto=单词走词典/长句走模型")


@app.get("/api/health", tags=["system"])
def health():
    return {"status": "ok", "app": "english-library-api", "api_key_required": True}


@app.get("/api/models/status")
def models_status(_: str = Depends(check_api_key)):
    return status_dict()


# 仅桌面端拉起的本机子进程提供此操作，普通 API Key 无权指定服务端文件路径。
_control_key = os.environ.pop("ETRA_MODEL_CONTROL_KEY", "")
if _control_key:
    class SwitchRequest(BaseModel):
        directory: str = Field(min_length=1, max_length=32767)
        require_cuda: bool

    @app.post("/api/models/translation", include_in_schema=False)
    def switch_model(req: SwitchRequest, request: Request, _: str = Depends(check_api_key)):
        token = request.headers.get("X-Etra-Control", "")
        if (not request.client or request.client.host not in ("127.0.0.1", "::1")
                or not secrets.compare_digest(token.encode(), _control_key.encode())):
            raise HTTPException(status_code=403, detail="仅允许管理该服务的本机 etra 切换模型")
        try:
            return engine.switch_translation_model(req.directory, req.require_cuda)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"切换失败，已保留原模型。{exc}") from exc


@app.post("/api/translate")
def translate(req: TranslateRequest, _: str = Depends(check_api_key)):
    return engine.translate(req.text, req.mode)


class IncrementalRequest(BaseModel):
    text: str = Field("", max_length=20_000, description="当前句累积的英文 partial 文本（可空）")
    session_id: str = Field("", max_length=128, description="会话标识，用于逐句缓存")
    reset: bool = Field(False, description="true 表示上一句结束，重置该会话缓冲")


@app.post("/api/translate/incremental")
def translate_incremental(req: IncrementalRequest, _: str = Depends(check_api_key)):
    return engine.incremental(req.text, req.session_id, req.reset)


@app.get("/api/dict")
def dict_lookup(word: str = Query(..., min_length=1), _: str = Depends(check_api_key)):
    e = engine.dict_query(word)
    if e is None:
        raise HTTPException(status_code=404, detail=f"word '{word}' not found in dictionary")
    return e


@app.get("/api/dict/suggest")
def dict_suggest(prefix: str = Query(..., min_length=1), limit: int = Query(10, ge=1, le=50), _: str = Depends(check_api_key)):
    return {"prefix": prefix, "words": engine.dict_suggest(prefix, limit)}


# 注意：这里必须是同步函数。FastAPI 会把同步端点放进线程池执行；写成 async def 的话，
# 下面的阻塞推理会直接跑在事件循环线程上，转写期间服务对任何请求（包括健康检查）都无响应。
@app.post("/api/transcribe")
def transcribe(
    file: UploadFile = File(...),
    quality: str = Form("default"),
    translate: bool = Form(False, description="是否同时输出中文译文"),
    _: str = Depends(check_api_key),
):
    if quality not in ("fast", "default", "accurate"):
        raise HTTPException(status_code=400, detail="quality must be fast|default|accurate")
    if file.size == 0:
        raise HTTPException(status_code=400, detail="empty file")
    try:
        return engine.transcribe(file.filename or "upload", file.file, quality=quality, translate=translate)
    except ValueError as e:
        # 不支持的扩展名、无法解码的内容都走这里；把原因带给调用方，别只回一个 400
        raise HTTPException(status_code=400, detail=f"无法处理该音频：{e}")


@app.post("/api/cache/clear")
def cache_clear(_: str = Depends(check_api_key)):
    engine.translate_cache.clear()
    return {"cleared": True}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000)
