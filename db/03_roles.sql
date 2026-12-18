-- 阶段 1.5：创建/更新只读账号（由 scripts/setup_roles.py 传入 psql 变量执行）
-- psql 变量：ro_user（只读账号名）、ro_password（密码）、db_name（数据库名）
-- 执行账号应为应用账号（biz_app，数据库和 9 张表的属主）。

SELECT format('CREATE ROLE %I LOGIN', :'ro_user')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'ro_user')
\gexec

ALTER ROLE :"ro_user" WITH LOGIN PASSWORD :'ro_password'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

-- 默认事务只读：即使将来误授权写权限，也只读
ALTER ROLE :"ro_user" SET default_transaction_read_only = on;

-- 数据库级：只允许连接
REVOKE ALL ON DATABASE :"db_name" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db_name" TO :"ro_user";

-- schema 级：只能使用 public，不能在 public 中创建对象
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO :"ro_user";
REVOKE CREATE ON SCHEMA public FROM :"ro_user";

-- 表级：只授予 SELECT，并显式回收所有写权限
GRANT SELECT ON ALL TABLES IN SCHEMA public TO :"ro_user";
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON ALL TABLES IN SCHEMA public FROM :"ro_user";

-- 序列：只读账号不能使用或修改序列
REVOKE USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public FROM :"ro_user";

-- 以后由当前账号（biz_app）新建的表，自动授予只读账号 SELECT
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO :"ro_user";
