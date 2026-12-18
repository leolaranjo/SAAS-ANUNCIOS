"""Cadastro e navegação com SQLite em memória e sem acesso externo."""
from contextlib import nullcontext
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from banco_dados import criar_tabelas
from test_publicacao import carregar_app


class Experiencia(TestCase):
    def setUp(self):
        self.web = carregar_app()
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        criar_tabelas(self.db)
        self.db.commit()
        self.web.banco = lambda: nullcontext(self.db)
        self.client = self.web.app.test_client()
        with self.client.session_transaction() as sessao:
            sessao.update(is_admin=True, csrf="teste")

    def cadastrar(self):
        dados = dict(csrf="teste", acao="gerar", nome="Loja", meta_ad_account_id="123",
                     meta_page_id="456", instagram_perfil="loja", whatsapp="11999999999")
        self.assertEqual(self.client.post("/admin", data=dados).status_code, 302)
        return self.db.execute("SELECT * FROM clientes").fetchone()

    def test_cadastro_edicao_e_login(self):
        cadastro = self.cadastrar()
        self.assertEqual(cadastro["instagram_perfil"], "@loja")
        self.assertEqual(cadastro["meta_page_id"], "456")
        pagina = self.client.get("/admin").get_data(as_text=True)
        for campo in ("meta_page_id", "instagram_perfil", "whatsapp", "meta_ad_account_id"):
            self.assertEqual(pagina.count(f'name="{campo}"'), 2)
        dados = dict(csrf="teste", acao="salvar_conta", id=cadastro["id"], meta_ad_account_id="123",
                     meta_page_id="998", instagram_perfil="@novaloja", whatsapp="21988888888")
        self.client.post("/admin", data=dados)
        self.client.post("/login", data={"codigo": cadastro["codigo"]})
        pagina = self.client.get("/").get_data(as_text=True)
        self.assertIn('data-default="998"', pagina)
        self.assertIn('value="@novaloja"', pagina)
        self.assertIn('value="21988888888"', pagina)
        self.assertEqual(self.client.post("/api/paginas").json["default_page_id"], "998")
        self.assertEqual(self.client.get("/admin").status_code, 302)

    def test_dados_invalidos_nao_alteram_cadastro(self):
        antes = self.cadastrar()
        for campo in ("meta_page_id", "instagram_perfil", "whatsapp"):
            dados = dict(csrf="teste", acao="salvar_conta", id=antes["id"])
            dados[campo] = "???"
            self.client.post("/admin", data=dados)
            self.assertEqual(self.db.execute("SELECT * FROM clientes").fetchone(), antes)

    def test_sem_anuncios(self):
        self.client.post("/login", data={"codigo": self.cadastrar()["codigo"]})
        tela = self.client.get("/meus-anuncios").get_data(as_text=True)
        self.assertIn('href="/">Criar meu primeiro anúncio', tela)
        self.assertIn("Custo por clique", tela)
        self.web.DEFAULT_TOKEN = "simulado"
        with patch("meus_anuncios._meta", return_value={"data": []}):
            self.assertEqual(self.client.get("/api/meus-anuncios").json, {"anuncios": [], "cursor": None})

    def test_migracao_sqlite_repetida(self):
        self.db.execute("DROP TABLE clientes")
        self.db.execute("CREATE TABLE clientes(id INTEGER PRIMARY KEY, whatsapp TEXT)")
        self.db.execute("INSERT INTO clientes VALUES(1, '11999999999')")
        self.db.commit()
        for _ in range(2):
            criar_tabelas(self.db)
            self.db.commit()
        registro = self.db.execute("SELECT * FROM clientes").fetchone()
        self.assertEqual(registro["whatsapp"], "11999999999")
        self.assertIsNone(registro["meta_page_id"])
        self.assertIsNone(registro["instagram_perfil"])
