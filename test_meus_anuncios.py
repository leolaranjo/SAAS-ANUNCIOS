"""Simula leituras e gravações na Meta sem usar tokens ou contas reais."""
import sqlite3
import campanhas
from unittest import TestCase
from unittest.mock import patch

from meus_anuncios import FalhaAnuncio, mudar_status


class StatusDosAnuncios(TestCase):
    def setUp(self):
        self.objetos = {
            "1": dict(id="1", account_id="88", adset_id="2", campaign_id="3", status="PAUSED"),
            "2": dict(id="2", account_id="88", campaign_id="3", status="PAUSED"),
            "3": dict(id="3", account_id="88", status="PAUSED"),
        }
        self.objetos["3"].update(name="Filareto Ads | Poder de compra: Baixo | WhatsApp", objective="OUTCOME_TRAFFIC")
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE config(chave TEXT PRIMARY KEY, valor TEXT NOT NULL)")
        self.addCleanup(self.db.close)
        campanhas.registrar(lambda: self.db, "act_88", "3", self.objetos["3"]["name"], "OUTCOME_TRAFFIC")
        self.ativos = []
        self.leituras = []
        self.escritas = []
        self.falha = None
        simular = patch("meus_anuncios._meta", side_effect=self.meta)
        simular.start()
        self.addCleanup(simular.stop)

    def meta(self, recurso, token, *, params=None, dados=None):
        if dados is None:
            self.leituras.append(recurso)
            if "/" in recurso:
                return {"data": self.ativos}
            return {k: self.objetos[recurso].get(k) for k in params["fields"].split(",")}
        self.escritas.append((recurso, dados["status"]))
        if recurso != self.falha:
            self.objetos[recurso]["status"] = dados["status"]
        return {"success": recurso != self.falha}

    def alterar(self, status="ACTIVE"):
        return mudar_status("act_88", "simulado", "1", status, banco=lambda: self.db)

    def test_ativa_os_tres(self):
        self.assertEqual(self.alterar(), {"status": "ACTIVE"})
        self.assertEqual(self.leituras, ["1", "2", "3", "3/adsets", "3/ads", "2", "3"])
        self.assertEqual(self.escritas, [("3", "ACTIVE"), ("2", "ACTIVE"), ("1", "ACTIVE")])

    def test_anuncio_ativo_bloqueado_pela_campanha(self):
        self.objetos["1"]["status"] = self.objetos["2"]["status"] = "ACTIVE"
        self.alterar()
        self.assertEqual(self.escritas, [("3", "ACTIVE")])

    def test_pais_ativos_nao_recebem_post(self):
        self.objetos["2"]["status"] = self.objetos["3"]["status"] = "ACTIVE"
        self.alterar()
        self.assertEqual(self.escritas, [("1", "ACTIVE")])

    def test_pausa_somente_anuncio(self):
        self.objetos["1"]["status"] = "ACTIVE"
        self.alterar("PAUSED")
        self.assertEqual(self.leituras, ["1"])
        self.assertEqual(self.escritas, [("1", "PAUSED")])

    def test_conta_estranha_em_qualquer_nivel(self):
        for chave in self.objetos:
            with self.subTest(chave=chave), patch.dict(self.objetos[chave], account_id="99"):
                with self.assertRaises(FalhaAnuncio) as erro:
                    self.alterar()
                self.assertEqual(erro.exception.codigo, 403)
                self.assertFalse(self.escritas)

    def test_vinculo_inconsistente(self):
        self.objetos["2"]["campaign_id"] = "4"
        with self.assertRaises(FalhaAnuncio):
            self.alterar()
        self.assertFalse(self.escritas)

    def test_pai_arquivado(self):
        self.objetos["3"]["status"] = "ARCHIVED"
        with self.assertRaises(FalhaAnuncio):
            self.alterar()
        self.assertFalse(self.escritas)

    def test_falha_parcial_interrompe_ativacao(self):
        self.falha = "2"
        with self.assertRaisesRegex(FalhaAnuncio, "Ativação parcial"):
            self.alterar()
        self.assertEqual(self.escritas, [("3", "ACTIVE"), ("2", "ACTIVE")])

    def test_externa_nao_ativa(self):
        self.objetos["3"]["name"] = "LEO | MCMV | 12/05/2026"
        with self.assertRaisesRegex(FalhaAnuncio, "externa"):
            self.alterar()
        self.assertFalse(self.escritas)

    def test_irmaos_exigem_confirmacao(self):
        from meus_anuncios import ConfirmarAtivacao
        self.ativos = [dict(id="9", status="ACTIVE")]
        with self.assertRaises(ConfirmarAtivacao) as erro:
            self.alterar()
        self.assertFalse(self.escritas)
        mudar_status("act_88", "simulado", "1", "ACTIVE", banco=lambda: self.db, confirmacao=erro.exception.chave)
        self.assertEqual([x[0] for x in self.escritas], ["3", "2", "1"])

    def test_pausa_conjunto_sem_pausar_campanha(self):
        for item in self.objetos.values():
            item["status"] = "ACTIVE"
        mudar_status("act_88", "simulado", "1", "PAUSED", banco=lambda: self.db, conjunto=True)
        self.assertEqual(self.escritas, [("2", "PAUSED")])

    def test_campanha_ainda_pausada_apos_post(self):
        original = self.meta
        def atrasada(recurso, token, **kwargs):
            if self.escritas and recurso == "3" and not kwargs.get("dados"):
                self.objetos["3"]["status"] = "PAUSED"
            return original(recurso, token, **kwargs)
        with patch("meus_anuncios._meta", side_effect=atrasada), self.assertRaisesRegex(FalhaAnuncio, "pausa em: Campanha"):
            self.alterar()

    def test_videos_pausados_nao_contam_dias(self):
        from meus_anuncios import consultar_anuncios
        grupo = dict(id="2", status="ACTIVE", start_time="2025-01-01T00:00:00+0000",
                     ads={"data": [{"effective_status": "PAUSED"}]})
        item = dict(self.objetos["1"], adset=grupo, campaign={"status": "ACTIVE"})
        with patch("meus_anuncios._meta", return_value={"data": [item]}):
            resultado = consultar_anuncios("act_88", "teste", "today", "")
        self.assertIn("Aguardando ativação", resultado["anuncios"][0]["fase"])
