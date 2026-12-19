"""Testes de publicação sem acesso à Meta, ao .env ou ao banco de produção."""
import importlib.util
import json
import os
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
        self.cliente = dict(id=2, nome="Teste", meta_ad_account_id="123", meta_page_id="777")
        self.camp = dict(id="10", account_id="123", objective="OUTCOME_TRAFFIC",
                         status="PAUSED", name="Campanha antiga", daily_budget="3000")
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
        mocks = patch.multiple(self.web, consultar_acesso=lambda codigo: (self.cliente, None),
                               consultar_objeto_meta=self.consultar, criar_objeto_meta=self.criar,
                               montar_criativo=lambda *args: {})
        mocks.start()
        self.addCleanup(mocks.stop)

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
        campos = dict(objetivo="whatsapp", whatsapp_modo="link_direto", whatsapp_numero="11999999999",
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
        self.assertIn("Campanha: Tráfego", resumo)
        self.assertIn("Conjunto: Maceió / Alagoas | Grupo 1", resumo)
        self.assertEqual(set(self.criados), {"adcreatives", "ads"})

    def test_paginas_e_grupo_cheio(self):
        for url in ("act_123/campaigns", "10/adsets", "20/ads"):
            self.paginas[url+"p2"] = self.paginas[url]
            self.paginas[url] = dict(data=[], paging=dict(next="sim", cursors=dict(after="p2")))
        self.paginas["20/ads"]["data"] = [dict(id="77", adset_id="20", status="ACTIVE")]
        self.enviar()
        self.assertNotIn("campaigns", self.criados)
        self.assertEqual(self.criados["adsets"]["name"], "Maceió / Alagoas | Grupo 2")
        self.assertNotIn("daily_budget", self.criados["adsets"])
        self.assertEqual(self.criados["ads"]["adset_id"], "21")

    def test_segundo_grupo_disponivel(self):
        self.paginas["20/ads"]["data"] = anuncios("20", 5)
        self.paginas["10/adsets"]["data"].append(dict(self.grupo, id="22", status="PAUSED"))
        self.paginas["22/ads"] = dict(data=[])
        self.enviar()
        self.assertEqual(self.criados["ads"]["adset_id"], "22")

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
        self.assertEqual(self.criados["adsets"]["targeting"], self.grupo["targeting"])
        self.assertEqual(self.criados["ads"]["status"], "PAUSED")
        self.assertEqual(self.criados["campaigns"]["name"], "ADV+ | OUTCOME_TRAFFIC")
        self.assertEqual(self.criados["adsets"]["name"], "Maceió / Alagoas | Grupo 1")

    def test_estado_diferente_e_orcamento_conjunto(self):
        self.camp.pop("daily_budget")
        self.paginas["search"]["data"] = [dict(self.cidade, type="region", name="Alagoas")]
        self.enviar()
        self.assertEqual(self.criados["adsets"]["targeting"], {"geo_locations":{"regions":[{"key":"55"}]}})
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
        pagina = self.enviar(orcamento_diario="90")
        self.assertIn("conjunto existente de Maceió / Alagoas", pagina)
        self.assertIn("Orçamento diário do conjunto mantido: R$ 20,50/dia", pagina)
        self.assertNotIn("adsets", self.criados)

    def test_resumo_compartilhado(self):
        pagina = self.enviar(orcamento_diario="80")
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

    def test_falha_contagem_nao_cria(self):
        self.paginas["20/ads"] = {"data": [], "paging": {"next": "sem cursor"}}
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


if __name__ == "__main__":
    main()
