"""应用配置：从仓库根目录 .env 读取，字段名与 .env 中的大写变量一一对应。"""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "ecommerce-analytics-agent"
    app_version: str = "0.1.0"
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    log_level: str = "INFO"

    # 生成模型（OpenAI 兼容接口）
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = "qwen-plus"
    llm_light_model: str = "qwen-flash"
    llm_timeout_s: int = 90

    # 向量模型（OpenAI 兼容接口）
    embedding_base_url: str = ""
    embedding_api_key: str = ""
    embedding_model: str = "text-embedding-v3"
    embedding_dim: int = 1024

    # 阶段 2：检索 / 执行 / 自修复
    retrieval_mode: str = "v2"  # v1=关键词+同义词；v2=pgvector 混合召回 + 轻量模型确认
    enable_llm_confirm: bool = True
    max_repair_rounds: int = 3
    sql_max_rows: int = 1000
    sql_timeout_ms: int = 5000

    # PostgreSQL
    pg_host: str = "localhost"
    pg_port: int = 5432
    pg_db: str = "biz_agent"
    pg_user: str = "biz_app"
    pg_password: str = ""
    pg_readonly_user: str = "biz_ro"
    pg_readonly_password: str = ""


settings = Settings()
