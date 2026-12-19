"""Testes de publicação sem acesso à Meta, ao .env ou ao banco de produção."""
import importlib.util
import json
import os
import sqlite3
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import MagicMock, patch


def carregar_app():
    spec = importlib.util.spec_from_file_location("app_web", Path(__file__).with_name("app_web.py"))
    web = importlib.util.module_from_spec(spec)
    with patch("dotenv.load_dotenv"), patch.dict(os.environ, {"DATABASE_URL": ""}, clear=True), \
            patch("banco_dados.conectar", return_value=nullcontext(MagicMock())):
        spec.loader.exec_module(web)
    web.app.config.update(TESTING=True, SECRET_KEY=os.urandom(32))
    return web


def anuncios(grupo, total):
    return [dict(id=str(i), adset_id=grupo, status="ACTIVE") for i in range(total)]


class Publicacao(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = carregar_app()

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE config(chave TEXT PRIMARY KEY, valor TEXT NOT NULL)")
        self.addCleanup(self.db.close)
        self.cliente = dict(id=2, nome="Teste", meta_ad_account_id="123", meta_page_id="777")
        self.camp = dict(id="10", account_id="123", objective="OUTCOME_TRAFFIC",
                         status="PAUSED", name="Filareto Ads | Poder de compra: Baixo | WhatsApp", daily_budget="3000")
        self.grupo = dict(id="20", campaign_id="10", status="ACTIVE", name="Grupo 1",
                          targeting={"geo_locations": {"cities": [{"key": "55", "radius": 17, "distance_unit": "kilometer"}]}})
        self.cidade = dict(key="55", country_code="BR", type="city", name="Maceió", region="Alagoas")
        self.paginas = {
            "search": {"data": [self.cidade]},
            "act_123/campaigns": {"data": [self.camp]},
            "10/adsets": {"data": [self.grupo]},
            "20/ads": {"data": anuncios("20", 4)},
        }
        self.criados = {}
        self.client = self.web.app.test_client()
        with self.client.session_transaction() as sessao:
            sessao["cliente_codigo"] = "TESTE"
        self.env = patch.dict(os.environ, {"META_ACCESS_TOKEN_2": "simulado", "META_AD_ACCOUNT_ID_2": "999"})
        self.env.start()
        self.addCleanup(self.env.stop)
        mocks = patch.multiple(self.web, banco=lambda: self.db, consultar_acesso=lambda codigo: (self.cliente, None),
                               consultar_objeto_meta=self.consultar, criar_objeto_meta=self.criar,
                               montar_criativo=lambda *args: {})
        mocks.start()
        self.addCleanup(mocks.stop)
        self.web.regras.registrar(self.web.banco, "act_123", "10", self.camp["name"], self.camp["objective"])

    def consultar(self, metodo, recurso, token, etapa, params):
        self.assertIs(metodo, self.web.requests.get)
        self.assertEqual(token, "simulado")
        return self.paginas[recurso + params.get("after", "")]

    def criar(self, conta, recurso, token, etapa, dados):
        self.assertEqual((conta, token), ("act_123", "simulado"))
        self.assertNotIn(recurso, self.criados)
        self.criados[recurso] = dados
        return {"campaigns": "11", "adsets": "21", "adcreatives": "31", "ads": "41"}[recurso]

    def enviar(self, sucesso=True, **opcoes):
        local = dict(self.paginas["search"]["data"][0])
        conta = "act_123" if self.cliente.get("meta_ad_account_id") else ""
        assinador = self.web.assinador_local(self.web.app.secret_key, 2, conta)
        local["assinatura"] = assinador.get_signature(self.web.identidade(local)).decode()
        if local["type"] == "city":
            local["radius"] = 17
        campos = dict(poder="baixo", objetivo="whatsapp", whatsapp_modo="link_direto", whatsapp_numero="11999999999",
                      orcamento_diario="30", dias="10", localizacoes=json.dumps([local]),
                      page_id="777", titulo_anuncio="Teste", texto_principal="Teste", status_publicacao="ACTIVE",
                      criativo_arquivo=(BytesIO(b"video"), "arquivo.mp4"))
        campos.update(opcoes)
        resposta = self.client.post("/", data=campos).get_data(as_text=True)
        self.assertEqual("Anúncio enviado com sucesso!" in resposta, sucesso)
        return resposta

    def test_reuso_pausada_com_quatro_ativos_e_outros_pausados(self):
        self.paginas["20/ads"]["data"].append(dict(id="99", adset_id="20", status="PAUSED"))
        self.enviar(forcar_trilha="1")
        self.assertEqual(set(self.criados), {"adcreatives", "ads"})
        self.assertEqual(self.criados["ads"]["adset_id"], "20")

    def test_cadastro_preenche_contatos_e_prevalece_sobre_pagina_enviada(self):
        self.cliente.update(whatsapp="11999999999", instagram_perfil="@loja")
        pagina = self.client.get("/").get_data(as_text=True)
        self.assertIn('value="@loja"', pagina)
        self.assertIn('value="11999999999"', pagina)
        self.assertIn('id="page-panel" aria-labelledby="creative-title" hidden', pagina)
        self.assertIn('data-default="777"', pagina)
        self.assertIn('id="buscar-local"', pagina)
        self.assertIn('id="mapa"', pagina)
        with patch.object(self.web, "montar_criativo", return_value={}) as montar:
            self.enviar(page_id="888", whatsapp_numero="21999999999")
            self.assertEqual(montar.call_args.args[2], "777")
            self.assertEqual(montar.call_args.args[6]["whatsapp_numero"], "5521999999999")

    def test_pagina_unica_sem_cadastro(self):
        self.cliente["meta_page_id"] = None
        with patch.object(self.web, "consultar_paginas", return_value=[{"id": "77"}]):
            self.enviar(page_id="")

    def test_pagina_de_outra_conta(self):
        self.cliente["meta_page_id"] = None
        with patch.object(self.web, "consultar_paginas", return_value=[{"id": "77"}]):
            self.enviar(False, page_id="999")
        self.assertFalse(self.criados)

    def test_sucesso_recolhido_e_proximos_passos(self):
        pagina = self.enviar(status_publicacao="PAUSED")
        self.assertIn("salvo pausado", pagina)
        self.assertIn('href="/meus-anuncios">Ir para Meus Anúncios', pagina)
        self.assertIn('href="/">Criar outro anúncio', pagina)
        visivel, detalhes = pagina.split("<details>")
        self.assertNotIn("OUTCOME_", visivel)
        self.assertNotIn("ID: <code>", visivel)
        self.assertIn("Ver detalhes técnicos", detalhes)
        self.assertIn("ID: <code>41", detalhes)

    def test_sucesso_ativo_em_analise(self):
        self.camp["status"] = "ACTIVE"
        self.assertIn("análise da Meta", self.enviar())

    def test_resumo_de_estruturas_antigas(self):
        self.camp["name"] = "Estratégia de Público Aberto | Tráfego"
        self.grupo["name"] = "Aberto | Maceió / Alagoas | Grupo 1"
        pagina = self.client.get("/").get_data(as_text=True)
        resumo = self.enviar()
        self.assertNotRegex(pagina + resumo, r"(?i)\baberto\b|foco no v[ií]deo")
        self.assertIn("Campanha: Filareto Ads | Poder de compra: Baixo | WhatsApp", resumo)
        self.assertIn("Conjunto: Maceió / Alagoas | Grupo 1", resumo)
        self.assertEqual(set(self.criados), {"campaigns", "adsets", "adcreatives", "ads"})

    def test_paginas_reutiliza_mesmo_grupo(self):
        for url in ("act_123/campaigns", "10/adsets", "20/ads"):
            self.paginas[url+"p2"] = self.paginas[url]
            self.paginas[url] = dict(data=[], paging=dict(next="sim", cursors=dict(after="p2")))
        self.paginas["20/ads"]["data"] = [dict(id="77", adset_id="20", status="ACTIVE")]
        self.enviar()
        self.assertNotIn("campaigns", self.criados)
        self.assertNotIn("adsets", self.criados)
        self.assertEqual(self.criados["ads"]["adset_id"], "20")

    def test_prefere_grupo_ativo(self):
        self.paginas["20/ads"]["data"] = anuncios("20", 5)
        self.paginas["10/adsets"]["data"].append(dict(self.grupo, id="22", status="PAUSED"))
        self.paginas["22/ads"] = dict(data=[])
        self.enviar()
        self.assertEqual(self.criados["ads"]["adset_id"], "20")

    def test_nova_campanha_e_segmentacao_geografica(self):
        self.paginas["act_123/campaigns"]["data"] = [
            dict(self.camp, status="ARCHIVED"), dict(self.camp, status="DELETED"),
            dict(self.camp, status="ACTIVE", objective="OUTCOME_SALES")]
        self.paginas["11/adsets"] = dict(data=[])
        self.enviar(genero="Masculino", age_min="40", status_publicacao="PAUSED")
        self.assertEqual(self.criados["campaigns"]["objective"], "OUTCOME_TRAFFIC")
        self.assertEqual(self.criados["campaigns"]["status"], "ACTIVE")
        self.assertEqual(self.criados["campaigns"]["daily_budget"], 3000)
        self.assertEqual(self.criados["adsets"]["status"], "ACTIVE")
        self.assertIn("end_time", self.criados["adsets"])
        self.assertEqual(self.criados["adsets"]["targeting"]["geo_locations"], self.grupo["targeting"]["geo_locations"])
        self.assertEqual(self.criados["ads"]["status"], "PAUSED")
        self.assertEqual(self.criados["campaigns"]["name"], self.camp["name"])
        self.assertEqual(self.criados["adsets"]["name"], "Maceió / Alagoas | Grupo 1")

    def test_estado_diferente_e_orcamento_conjunto(self):
        self.camp.pop("daily_budget")
        self.paginas["search"]["data"] = [dict(self.cidade, type="region", name="Alagoas")]
        self.enviar()
        self.assertEqual(self.criados["adsets"]["targeting"]["geo_locations"], {"regions":[{"key":"55"}]})
        self.assertEqual(self.criados["adsets"]["daily_budget"], 3000)

    def test_diario_sem_termino(self):
        self.camp.pop("daily_budget")
        self.paginas["10/adsets"]["data"] = []
        pagina = self.enviar(dias="", orcamento_diario="15,99")
        grupo = self.criados["adsets"]
        self.assertEqual(grupo["daily_budget"], 1599)
        self.assertNotIn("end_time", grupo)
        self.assertEqual(grupo["status"], "ACTIVE")
        self.assertIn("R$ 15,99/dia", pagina)

    def test_diario_com_prazo(self):
        from datetime import datetime, timedelta, timezone
        self.paginas["act_123/campaigns"]["data"] = []
        self.paginas["11/adsets"] = dict(data=[])
        antes = datetime.now(timezone.utc)
        self.enviar(orcamento_diario="42.55", dias="7")
        self.assertEqual(self.criados["campaigns"]["daily_budget"], 4255)
        fim = datetime.strptime(self.criados["adsets"]["end_time"], "%Y-%m-%dT%H:%M:%S%z")
        self.assertLess(abs(fim - antes - timedelta(days=7)), timedelta(seconds=5))

    def test_prazo_e_valor_invalidos(self):
        for prazo in ("0", "-1", "3.5", "9999999999999"):
            self.enviar(False, dias=prazo)
        for valor in ("", "0", "-10", "NaN", "3.141"):
            self.enviar(False, orcamento_diario=valor)
        self.assertFalse(self.criados)

    def test_resumo_verba_existente(self):
        self.grupo["daily_budget"] = "2050"
        self.camp.pop("daily_budget")
        pagina = self.enviar(orcamento_diario="20.50")
        self.assertIn("conjunto existente de Maceió / Alagoas", pagina)
        self.assertIn("Orçamento diário do conjunto mantido: R$ 20,50/dia", pagina)
        self.assertNotIn("adsets", self.criados)

    def test_resumo_compartilhado(self):
        pagina = self.enviar(orcamento_diario="30")
        self.assertIn("compartilhado da campanha mantido: R$ 30,00/dia", pagina)

    def test_sem_verba_diaria(self):
        self.camp.pop("daily_budget")
        self.assertIn("não informou o valor diário", self.enviar())
        self.assertIn("Não há valor diário fixo", self.web.resumo_verba(None, {"lifetime_budget": "6000"}))

    def test_formulario_sem_seletor_de_cobranca(self):
        pagina = self.client.get("/").get_data(as_text=True)
        self.assertIn("Quanto investir por dia (R$)", pagina)
        self.assertIn("Por quantos dias? — opcional", pagina)
        self.assertIn("O pagamento dos anúncios é cobrado direto na sua conta da Meta (saldo ou cartão cadastrado lá).", pagina)
        formulario = pagina.split("<form ", 1)[1].split("</form>", 1)[0]
        self.assertNotRegex(formulario, r'(?i)\bpix\b|cartão de crédito|cobranca|valor_total|payment-preview|name="dias"[^>]*required')
        self.assertEqual(self.web.API_VERSION, "v24.0")

    def test_recarga_nas_duas_telas(self):
        for rota in ("/", "/meus-anuncios"):
            pagina = self.client.get(rota).get_data(as_text=True)
            self.assertIn('asset_id=123" target="_blank" rel="noopener noreferrer"', pagina)
            self.assertIn("Recarregar saldo (Pix / Cartão)", pagina)
        self.cliente["meta_ad_account_id"] = ""
        with patch.dict(os.environ, {"META_AD_ACCOUNT_ID_2": ""}):
            for rota in ("/", "/meus-anuncios"):
                self.assertNotIn("billing_hub", self.client.get(rota).get_data(as_text=True))

    def test_erro_de_pagamento(self):
        erro = self.web.ErroMeta("Insufficient funds <script>teste</script>", codigo=100, http_status=400)
        with patch.object(self.web, "criar_objeto_meta", side_effect=erro):
            pagina = self.enviar(False)
        self.assertIn("Confira o saldo", pagina)
        self.assertIn("asset_id=123", pagina)
        self.assertIn("<details><summary>Ver detalhes técnicos", pagina)
        self.assertIn("Insufficient funds &lt;script&gt;", pagina)

    def test_falha_paginacao_nao_cria(self):
        self.paginas["10/adsets"] = {"data": [], "paging": {"next": "sem cursor"}}
        self.enviar(False)
        self.assertFalse(self.criados)

    def test_regiao_adulterada_nao_amplia_para_brasil(self):
        local = self.client.get("/api/localizacoes?q=Maceio").get_json()[0]
        self.enviar(False, localizacoes=json.dumps([dict(local, region="SP", radius=17)]))
        self.assertFalse(self.criados)

    def test_sem_conta_nao_usa_conta_global(self):
        self.cliente["meta_ad_account_id"] = None
        with patch.dict(os.environ, {"META_AD_ACCOUNT_ID_2": ""}), \
                patch.object(self.web, "DEFAULT_ACCOUNT_ID", "act_123"):
            self.enviar(False)
            self.assertFalse(self.criados)

    def test_publicacao_simultanea(self):
        with self.web.reservar_publicacao("act_123", "OUTCOME_TRAFFIC"):
            self.assertIn("em andamento", self.enviar(False))
            self.assertFalse(self.criados)
        self.enviar()

    def test_campanha_ativa_preferida(self):
        self.paginas["act_123/campaigns"]["data"].append(dict(self.camp, id="12", status="ACTIVE"))
        self.web.regras.registrar(self.web.banco, "act_123", "12", self.camp["name"], self.camp["objective"])
        self.paginas["12/adsets"] = dict(data=[])
        self.enviar()
        self.assertEqual(self.criados["adsets"]["campaign_id"], "12")

    def test_campanha_incompleta_nao_cria_duplicata(self):
        self.paginas["act_123/campaigns"] = {"error": {"code": 190}}
        self.enviar(False)
        self.assertFalse(self.criados)

    def test_falha_upload_preserva_grupo(self):
        with patch.object(self.web, "montar_criativo", side_effect=self.web.ErroMeta("upload")), \
                patch.object(self.web, "consultar_objeto_meta", wraps=self.consultar) as api:
            self.enviar(False)
            self.assertTrue(all(c.args[0] == self.web.requests.get for c in api.call_args_list))
            self.assertFalse(self.criados)


    def test_poder_obrigatorio_e_sem_idade(self):
        pagina = self.client.get("/").text
        self.assertEqual(pagina.count('name="poder"'), 3)
        self.assertNotIn('name="age_min"', pagina)
        self.assertIn("Marque pelo menos", self.enviar(False, poder=[]))
        self.assertFalse(self.criados)

    def test_perfil_novo(self):
        self.enviar(poder=["alto", "baixo"])
        self.assertEqual(self.criados["campaigns"]["name"], "Filareto Ads | Poder de compra: Baixo + Alto | WhatsApp")
        self.assertEqual(self.criados["adsets"]["campaign_id"], "11")
        self.assertEqual(self.criados["adsets"]["targeting"]["age_min"], 18)
        self.assertEqual(self.criados["adsets"]["targeting"]["targeting_automation"], {"advantage_audience": 1})
        with self.web.banco() as db:
            self.assertTrue(self.web.regras.ler(db, "campanha:act_123:11"))

    def test_copia_externa_e_nome_antigo(self):
        self.paginas["act_123/campaigns"]["data"] = [
            dict(self.camp, name="LEO | MCMV | 12/05/2026"),
            dict(self.camp, id="88"), dict(self.camp, name="Filareto Ads | WhatsApp")]
        self.enviar()
        self.assertIn("campaigns", self.criados)

    def test_troca_raio(self):
        self.grupo["targeting"]["geo_locations"]["cities"][0]["radius"] = 18
        self.enviar()
        self.assertNotIn("campaigns", self.criados)
        self.assertEqual(self.criados["adsets"]["campaign_id"], "10")

    def preflight(self, verba):
        cidade = self.client.get("/api/localizacoes?q=Maceio").json[0]
        return self.client.post("/api/pre-checagem", data=dict(
            poder="baixo", objetivo="whatsapp", whatsapp_modo="link_direto", whatsapp_numero="11999999999",
            localizacoes=json.dumps([dict(cidade, radius=17)]), orcamento_diario=verba)).json

    def test_verba_sem_confirmacao_e_confirmacao_desatualizada(self):
        self.assertFalse(self.preflight("30")["alteracao"])
        self.assertIn("Confirme a mudança", self.enviar(False, orcamento_diario="60"))
        plano = self.preflight("60")
        self.assertEqual((plano["campanha"], plano["conjunto"], plano["atual"]), ("PAUSED", "ACTIVE", 3000))
        self.assertTrue(plano["grande"])
        self.camp["daily_budget"] = 3500
        self.enviar(False, orcamento_diario="60", confirmacao_verba=plano["confirmacao"])
        self.assertFalse(self.criados)

    def atualizar(self, nivel, alvo):
        plano = self.preflight("60,09")
        self.assertEqual(plano["nivel"], nivel)
        def meta(metodo, recurso, token, etapa, **kw):
            if metodo is self.web.requests.post:
                self.assertEqual((recurso, kw["data"]), (alvo, {"daily_budget": 6009}))
                return {"success": True}
            return self.consultar(metodo, recurso, token, etapa, **kw)
        with patch.object(self.web, "consultar_objeto_meta", side_effect=meta) as api:
            pagina = self.enviar(orcamento_diario="60,09", confirmacao_verba=plano["confirmacao"])
            self.assertIn("Orçamento atualizado", pagina)
            self.assertEqual(sum(call.args[0] is self.web.requests.post for call in api.call_args_list), 1)

    def test_verba_cbo(self):
        self.atualizar("campanha", "10")

    def test_verba_abo(self):
        self.grupo["daily_budget"] = self.camp.pop("daily_budget")
        self.atualizar("conjunto", "20")

    def test_lote(self):
        for n in (0, 1, 2, 4, 5):
            with self.subTest(n=n):
                self.verificar_lote(n)

    def test_lote_interrompido(self):
        self.verificar_lote(4, falha=True)

    def verificar_lote(self, n, falha=False):
        anuncios, arquivos, criativos = [], [], []
        def montar(conta, token, pagina, arquivo, capa, ext, form, destino, linha):
            arquivos.append(arquivo)
            if falha and len(arquivos) == 2:
                raise self.web.ErroMeta("Invalid video", codigo=100, http_status=400)
            linha["id"] = str(700 + len(arquivos))
            return dict(texto=form["texto_principal"])
        def criar(conta, recurso, token, etapa, dados):
            if recurso == "adcreatives":
                criativos.append(dados)
                return str(800 + len(criativos))
            self.assertEqual(recurso, "ads")
            anuncios.append(dados)
            return str(900 + len(anuncios))
        with patch.object(self.web, "montar_criativo", side_effect=montar), \
                patch.object(self.web, "criar_objeto_meta", side_effect=criar):
            pagina = self.enviar(1 <= n <= 4 and not falha, status_publicacao="PAUSED",
                criativo_arquivo=[(BytesIO(b"video"*120000), f"{i}.mp4") for i in range(n)],
                titulo_anuncio=[f"T{i}" for i in range(n)], texto_principal=[f"L{i}" for i in range(n)])
        self.assertEqual(len(anuncios), 1 if falha else n if 1 <= n <= 4 else 0)
        self.assertTrue(all(arq.stream.closed for arq in arquivos))
        for i, anuncio in enumerate(anuncios):
            self.assertEqual((anuncio["adset_id"], anuncio["status"], anuncio["name"]), ("20", "PAUSED", f"T{i}"))
            self.assertEqual(criativos[i]["object_story_spec"], {"texto": f"L{i}"})
        if falha:
            for texto in ("Anúncio nº 901", "Falha em Upload", "formato e o tamanho", "Não enviado"):
                self.assertIn(texto, pagina)

    def test_whatsapp_sem_aviso_tecnico(self):
        def meta(metodo, recurso, token, etapa, **kw):
            if recurso == "777":
                raise self.web.ErroMeta("pages_read_engagement", codigo=100, http_status=400)
            return self.consultar(metodo, recurso, token, etapa, **kw)
        with patch.object(self.web, "consultar_objeto_meta", side_effect=meta):
            pagina = self.enviar(whatsapp_modo="api_oficial")
        self.assertNotIn("pages_read_engagement", pagina)
        self.assertNotIn("erro 100", pagina)


    def test_conta_cliente_exclusiva_pre_checagem(self):
        self.assertEqual(self.web.app.test_client().post("/api/pre-checagem").status_code, 401)
        with self.client.session_transaction() as sessao:
            sessao["is_admin"] = True
        self.assertEqual(self.client.post("/api/pre-checagem").status_code, 403)

    def test_erro_orcamento_e_valores_invalidos(self):
        confirmacao = self.preflight("40")["confirmacao"]
        def meta(metodo, recurso, token, etapa, **kw):
            if metodo == self.web.requests.post:
                raise self.web.ErroMeta("Budget too low", codigo=100, http_status=400)
            return self.consultar(metodo, recurso, token, etapa, **kw)
        with patch.object(self.web, "consultar_objeto_meta", side_effect=meta):
            pagina = self.enviar(False, orcamento_diario="40", confirmacao_verba=confirmacao)
        self.assertIn("valor mínimo", pagina)
        self.assertFalse(self.criados)

    def test_lote_valida_antes_de_criar(self):
        self.enviar(False, criativo_arquivo=(BytesIO(b"foto"), "imagem.jpg"))
        self.enviar(False, titulo_anuncio="")
        self.enviar(False, texto_principal="")
        self.enviar(False, criativo_arquivo=(BytesIO(b""), "vazio.mov"))
        with patch.dict(self.web.app.config, MAX_CONTENT_LENGTH=1024):
            resposta = self.client.post("/", data={"criativo_arquivo": (BytesIO(b"x"*2048), "maior.mp4")})
            self.assertEqual(resposta.status_code, 413)
        self.assertFalse(self.criados)

    def test_horario_reuso_e_pais_pausados(self):
        self.grupo.update(status="PAUSED", end_time="2026-12-24T14:25:00+0000")
        pagina = self.enviar()
        self.assertIn("Campanha pausada", pagina)
        self.assertIn("Conjunto pausado", pagina)
        self.assertIn("24/12/2026 às 11:25 (horário de Brasília)", pagina)
        self.assertNotIn("14:25", pagina)


if __name__ == "__main__":
    main()
