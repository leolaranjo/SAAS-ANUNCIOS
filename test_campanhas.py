from datetime import datetime, timedelta
from itertools import combinations
import sqlite3

import pytest
import campanhas as c


def test_sete_perfis():
    perfis = ("baixo", "medio", "alto")
    assert len({c.combinacao(chaves) for n in range(1, 4) for chaves in combinations(perfis, n)}) == 7
    assert c.combinacao(["alto", "baixo"]) == c.combinacao(["baixo", "alto"]) == "Baixo + Alto"
    with pytest.raises(ValueError):
        c.combinacao([])
    with pytest.raises(ValueError):
        c.combinacao(["baixo", "outro"])


def test_brasilia():
    assert c.horario("2026-12-24T14:25:00+0000") == "24/12/2026 às 11:25 (horário de Brasília)"


@pytest.mark.parametrize("dia", range(1, 8))
def test_dias_completos(dia):
    inicio = datetime(2026, 12, 20, 23, tzinfo=c.BRASILIA)
    grupo = dict(start_time=inicio.isoformat(), created_time="2026-11-10T01:00:00+0000")
    agora = inicio + timedelta(days=dia, seconds=-1)
    assert c.fase_teste(grupo, True, agora) == f"Fase de teste — Dia {dia} de 7"
    assert c.fase_teste(grupo, False, agora).startswith("Aguardando")
    assert c.fase_teste(grupo, True, inicio - timedelta(seconds=1)).startswith("Aguardando")
    assert c.fase_teste({}, True, agora).startswith("Aguardando")
    assert c.fase_teste(grupo, True, inicio + timedelta(days=7)) == "Pronto para avaliar"


def test_intervalo_pausado_nao_conta():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE config(chave TEXT PRIMARY KEY, valor TEXT NOT NULL)")
    inicio = datetime(2026, 12, 1, tzinfo=c.BRASILIA)
    grupo = dict(id="20", created_time=inicio.isoformat())
    def fase(dia, ativo):
        return c.acompanhar(db, "act_1", grupo, ativo, inicio + timedelta(days=dia))
    assert "Dia 1" in fase(0, True)
    assert "Aguardando" in fase(2, False)
    assert "Dia 3" in fase(10, True)
    assert "Pronto" in fase(15, True)
    db.close()
