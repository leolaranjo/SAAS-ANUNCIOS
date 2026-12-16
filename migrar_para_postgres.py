"""Migração pontual. Execute antes de abrir o servidor para cadastros."""
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from dotenv import load_dotenv

from banco_dados import conectar, criar_tabelas


def migrar():
    pasta = Path(__file__).resolve().parent
    load_dotenv(pasta / ".env")
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        raise ValueError("DATABASE_URL ausente")

    origem = (pasta / "saas_acessos.db").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(origem, uri=True)) as local:
        local.execute("BEGIN")
        clientes = local.execute("""SELECT id,nome,whatsapp,codigo,ativo,expira_em,
                                    criado_em,ultimo_acesso FROM clientes""").fetchall()
        config = local.execute("SELECT chave,valor FROM config").fetchall()

    novos = configuracoes = 0
    with conectar(url) as db:
        criar_tabelas(db)
        db.execute("LOCK TABLE clientes IN SHARE ROW EXCLUSIVE MODE")
        for cliente in clientes:
            # Preserva edições posteriores. Um ID associado a outro código
            # gera erro de unicidade e desfaz a transação inteira.
            novos += db.execute("""INSERT INTO clientes
                (id,nome,whatsapp,codigo,ativo,expira_em,criado_em,ultimo_acesso)
                VALUES (?,?,?,?,?,?,?,?) ON CONFLICT (codigo) DO NOTHING""", cliente).rowcount
        for item in config:
            configuracoes += db.execute("""INSERT INTO config (chave,valor)
                VALUES (?,?) ON CONFLICT (chave) DO NOTHING""", item).rowcount

        # Não retroceder a sequência após exclusões ou novas execuções.
        db.execute("""WITH sequencia AS (
                SELECT pg_get_serial_sequence('clientes','id')::regclass AS seq
            ), limites AS (
                SELECT seq, GREATEST((SELECT MAX(id) FROM clientes),
                       pg_sequence_last_value(seq)) AS ultimo FROM sequencia
            )
            SELECT setval(seq, ultimo, true) FROM limites WHERE ultimo IS NOT NULL""")
    return novos, configuracoes


if __name__ == "__main__":
    try:
        novos, configuracoes = migrar()
    except Exception:
        # Evita expor URLs, parâmetros SQL e dados de clientes no terminal.
        sys.exit(1)
    print(f"clientes: {novos}")
    print(f"config: {configuracoes}")
