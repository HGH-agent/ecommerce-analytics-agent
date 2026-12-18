-- 阶段 2.4：schema 文档向量索引（pgvector），用于 schema 检索 v2 的混合召回
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS schema_embeddings (
    id BIGSERIAL PRIMARY KEY,
    doc_type VARCHAR(20) NOT NULL,          -- table / metric / dimension / time / example
    doc_key VARCHAR(100) NOT NULL,          -- 表名 / 指标英文名 / 维度英文名 / 时间表达英文名 / 示例 ID
    title TEXT NOT NULL,                    -- 文档标题（表注释 / 指标中文名 / 示例问题等）
    content TEXT NOT NULL,                  -- 用于 embedding 的完整文本
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,  -- 关联的表、指标、示例 ID 等
    embedding vector(1024) NOT NULL,        -- text-embedding-v3，1024 维
    model VARCHAR(64) NOT NULL,             -- embedding 模型名
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_schema_embeddings_type_key UNIQUE (doc_type, doc_key)
);

COMMENT ON TABLE schema_embeddings IS 'schema 文档向量索引：表/字段注释、指标口径、维度、时间表达、示例问题的 embedding，用于 schema 检索 v2 混合召回。';
COMMENT ON COLUMN schema_embeddings.doc_type IS '文档类型：table（表）/ metric（指标）/ dimension（维度）/ time（时间表达）/ example（示例 SQL）。';
COMMENT ON COLUMN schema_embeddings.doc_key IS '文档唯一键：表名、指标/维度/时间表达的英文名或示例 ID。';
COMMENT ON COLUMN schema_embeddings.title IS '文档标题：表注释摘要、指标中文名、维度中文名、示例问题等。';
COMMENT ON COLUMN schema_embeddings.content IS '参与 embedding 的文本内容（表结构说明、口径定义、示例 SQL 等）。';
COMMENT ON COLUMN schema_embeddings.metadata IS '结构化元数据：关联的表名列表 tables、指标英文名列表 metrics、示例 ID 等，用于向量召回后映射回表。';
COMMENT ON COLUMN schema_embeddings.embedding IS '文档向量（text-embedding-v3，1024 维），使用余弦距离检索。';
COMMENT ON COLUMN schema_embeddings.model IS '生成该向量的 embedding 模型名称。';
COMMENT ON COLUMN schema_embeddings.updated_at IS '最近一次重建该向量的时间。';

CREATE INDEX IF NOT EXISTS idx_schema_embeddings_hnsw
    ON schema_embeddings USING hnsw (embedding vector_cosine_ops);
