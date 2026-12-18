"""Conexões e esquema compartilhados pelo servidor e pela migração."""
import sqlite3
from contextlib import closing, contextmanager
from urllib.parse import parse_qsl, urlsplit


class CursorPostgres:
    def __init__(self, cursor):
        self.cursor = cursor

    def execute(self, sql, parametros=None):
        # Nas consultas deste projeto, ? é usado apenas como parâmetro.
        self.cursor.execute(sql.replace("?", "%s"), parametros)
        return self.cursor


def url_postgres(url):
    url = url.strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if not url.startswith("postgresql://"):
        raise ValueError("DATABASE_URL inválida")
    partes = urlsplit(url)
    if not any(k == "sslmode" and v for k, v in parse_qsl(partes.query)):
        url += ("&" if "?" in url else "?") + "sslmode=require"
    return url


@contextmanager
def conectar(url, arquivo=None):
    if url:
        import psycopg2
        from psycopg2.extras import RealDictCursor

        with closing(psycopg2.connect(url_postgres(url))) as conexao, conexao:
            with conexao.cursor(cursor_factory=RealDictCursor) as cursor:
                yield CursorPostgres(cursor)
    else:
        with closing(sqlite3.connect(arquivo)) as conexao, conexao:
            conexao.row_factory = sqlite3.Row
            yield conexao


def criar_tabelas(db):
    if isinstance(db, CursorPostgres):
        # Serializa a criação inicial entre processos do Gunicorn e a migração.
        db.execute("SELECT pg_advisory_xact_lock(74023519)")
        pk = "SERIAL PRIMARY KEY"
    else:
        db.execute("BEGIN IMMEDIATE")
        pk = "INTEGER PRIMARY KEY AUTOINCREMENT"
    db.execute(f"""CREATE TABLE IF NOT EXISTS clientes (
        id {pk}, nome TEXT NOT NULL, whatsapp TEXT,
        codigo TEXT UNIQUE NOT NULL, ativo INTEGER NOT NULL DEFAULT 1,
        expira_em TEXT, criado_em TEXT NOT NULL, ultimo_acesso TEXT, meta_ad_account_id TEXT,
        meta_page_id TEXT, instagram_perfil TEXT
    )""")
    colunas = ("meta_ad_account_id", "meta_page_id", "instagram_perfil")
    if isinstance(db, CursorPostgres):
        for coluna in colunas:
            db.execute(f"ALTER TABLE clientes ADD COLUMN IF NOT EXISTS {coluna} TEXT")
    else:
        existentes = {col["name"] for col in db.execute("PRAGMA table_info(clientes)")}
        for coluna in colunas:
            if coluna not in existentes:
                db.execute(f"ALTER TABLE clientes ADD COLUMN {coluna} TEXT")
    db.execute("CREATE TABLE IF NOT EXISTS config (chave TEXT PRIMARY KEY, valor TEXT NOT NULL)")
