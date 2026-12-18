#!/usr/bin/env python3
"""阶段 1.5：创建/更新只读账号 biz_ro（应用账号 biz_app 保持不变），并验证只读账号不能写。

用法：python scripts/setup_roles.py
前置：db 容器已启动；biz_app 已拥有 9 张业务表；.env 中有 PG_READONLY_USER / PG_READONLY_PASSWORD。
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROLES_SQL = ROOT / "db" / "03_roles.sql"


def load_env():
    env = {}
    for raw in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    docker = shutil.which("docker")
    if not docker:
        print("ERROR: 未找到 docker 命令，请确认 Docker Desktop 已启动且 docker 在 PATH 中")
        return 1

    env = load_env()
    pg_user, pg_db = env["PG_USER"], env["PG_DB"]
    ro_user, ro_pw = env["PG_READONLY_USER"], env["PG_READONLY_PASSWORD"]

    def run_psql(args, *, stdin_file=None, pg_password=None):
        cmd = [docker, "compose", "exec", "-T"]
        sub_env = os.environ.copy()
        if pg_password is not None:
            cmd += ["-e", "PGPASSWORD"]
            sub_env["PGPASSWORD"] = pg_password
        cmd += ["db", "psql", "-v", "ON_ERROR_STOP=1", "--no-psqlrc", "-q"] + args
        fh = open(stdin_file, "rb") if stdin_file else subprocess.DEVNULL
        try:
            return subprocess.run(
                cmd, cwd=str(ROOT), stdin=fh, capture_output=True, text=True,
                encoding="utf-8", errors="replace", env=sub_env,
            )
        finally:
            if stdin_file:
                fh.close()

    # 1) 执行角色与权限 SQL（以应用账号 biz_app 身份）
    res = run_psql([
        "-U", pg_user, "-d", pg_db,
        "-v", f"ro_user={ro_user}", "-v", f"ro_password={ro_pw}", "-v", f"db_name={pg_db}",
        "-f", "-",
    ], stdin_file=ROLES_SQL)
    if res.returncode != 0:
        print("[FAIL] 应用 db/03_roles.sql 失败")
        print((res.stdout + res.stderr).strip()[:2000])
        return 1
    print(f"[roles] 只读账号 {ro_user} 已创建/更新（应用账号 {pg_user} 为库表属主）")

    def ro_query(sql):
        return run_psql(
            ["-h", "127.0.0.1", "-p", "5432", "-U", ro_user, "-d", pg_db, "-t", "-A", "-c", sql],
            pg_password=ro_pw,
        )

    # 2) 只读账号通过 TCP + 密码登录并执行 SELECT
    res = ro_query("SELECT current_user || '|' || current_database() || '|' || count(*) FROM orders;")
    if res.returncode != 0 or not res.stdout.strip().endswith("|99441"):
        print("[FAIL] 只读账号登录或 SELECT 失败：", (res.stdout + res.stderr).strip()[:500])
        return 1
    print("[ok] 只读账号 TCP 密码登录成功；SELECT orders 行数 = 99441")

    # 3) 权限位检查（以 biz_app 查询系统函数）
    priv_sql = (
        f"SELECT has_table_privilege('{ro_user}','public.orders','SELECT'),"
        f"has_table_privilege('{ro_user}','public.orders','INSERT'),"
        f"has_table_privilege('{ro_user}','public.orders','UPDATE'),"
        f"has_table_privilege('{ro_user}','public.orders','DELETE'),"
        f"has_schema_privilege('{ro_user}','public','CREATE'),"
        f"has_database_privilege('{ro_user}','{pg_db}','CREATE');"
    )
    res = run_psql(["-U", pg_user, "-d", pg_db, "-t", "-A", "-F", "|", "-c", priv_sql])
    flags = res.stdout.strip().split("|")
    expected = ["t", "f", "f", "f", "f", "f"]
    if flags != expected:
        print(f"[FAIL] 权限位不符合预期：got={flags} expected={expected}")
        return 1
    print("[ok] 权限位：SELECT=允许；INSERT/UPDATE/DELETE/建表/建库=拒绝")

    # 4) 实际写操作验证（全部应被拒绝）
    tests = [
        ("INSERT", "INSERT INTO category_translation (product_category_name, product_category_name_english) VALUES ('__ro_test__','__ro_test__');"),
        ("UPDATE", "UPDATE orders SET order_status = order_status WHERE order_id = (SELECT order_id FROM orders LIMIT 1);"),
        ("DELETE", "DELETE FROM order_reviews WHERE order_id = (SELECT order_id FROM order_reviews LIMIT 1);"),
        ("CREATE TABLE", "CREATE TABLE public.__ro_write_test (id int);"),
    ]
    all_denied = True
    for name, sql in tests:
        res = ro_query(sql)
        lines = (res.stderr or res.stdout).strip().splitlines()
        msg = lines[-1] if lines else "(no message)"
        if res.returncode == 0:
            all_denied = False
            print(f"[FAIL] {name} 竟然执行成功了！")
        else:
            print(f"[denied] {name}: {msg[:120]}")
    if not all_denied:
        return 1

    print("ALL ROLE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
