"""Regras comuns de identificação, orçamento e tempo das campanhas."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    BRASILIA = ZoneInfo("America/Sao_Paulo")
except ZoneInfoNotFoundError:
    BRASILIA = timezone(timedelta(hours=-3))


def instante(valor):
    if not valor:
        return None
    try:
        data = valor if isinstance(valor, datetime) else datetime.fromisoformat(valor)
        return data.astimezone(BRASILIA) if data.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


def horario(valor):
    data = instante(valor)
    return data.strftime("%d/%m/%Y às %H:%M (horário de Brasília)") if data else "Não informado"


PERFIS = {"baixo": "Baixo", "medio": "Médio", "alto": "Alto"}
OBJETIVOS = {"whatsapp": "WhatsApp", "visita_perfil": "Instagram", "venda_digital": "Vendas"}


def combinacao(valores):
    if not valores or set(valores) - PERFIS.keys():
        raise ValueError("Marque pelo menos uma opção de poder de compra.")
    return " + ".join(rotulo for chave, rotulo in PERFIS.items() if chave in valores)


def nome_campanha(form):
    return f"Filareto Ads | Poder de compra: {combinacao(form['poder'])} | {OBJETIVOS[form['objetivo']]}"


def objetivo_meta(form):
    if form["objetivo"] == "whatsapp" and form["whatsapp_modo"] == "api_oficial":
        return "OUTCOME_ENGAGEMENT"
    if form["objetivo"] == "venda_digital" and not form["sem_pixel"]:
        return "OUTCOME_SALES"
    return "OUTCOME_TRAFFIC"


def centavos(valor):
    valor = valor.strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,15}(?:\.[0-9]{1,2})?", valor):
        raise ValueError("Informe um orçamento diário válido.")
    total = int(Decimal(valor) * 100)
    if total < 100:
        raise ValueError("Informe pelo menos R$ 1,00 por dia.")
    return total


def reais(valor):
    return f"R$ {valor // 100},{valor % 100:02d}/dia"


def salvar(db, chave, valor):
    db.execute("INSERT INTO config(chave,valor) VALUES (?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
               (chave, json.dumps(valor, ensure_ascii=False)))


def ler(db, chave):
    linha = db.execute("SELECT valor FROM config WHERE chave=?", (chave,)).fetchone()
    return json.loads(linha["valor"]) if linha else None


def registrar(banco, conta, campanha_id, nome, objetivo):
    with banco() as db:
        salvar(db, f"campanha:{conta}:{campanha_id}", [nome, objetivo])


def propria(banco, conta, campanha):
    nome = campanha.get("name") or ""
    if not nome.startswith("Filareto Ads | Poder de compra: "):
        return False
    with banco() as db:
        return ler(db, f"campanha:{conta}:{campanha['id']}") == [nome, campanha.get("objective")]


def fase_teste(grupo, ativo, agora=None, registro=None):
    # start_time é o início programado do conjunto. created_time só é usado na ausência dele.
    inicio = instante(grupo.get("start_time") or grupo.get("created_time"))
    agora = agora or datetime.now(BRASILIA)
    espera = "Aguardando ativação (rode por pelo menos 7 dias)"
    if not ativo or not inicio or inicio > agora:
        return espera
    dados = registro or {}
    desde = instante(dados.get("desde")) or inicio
    segundos = dados.get("acumulado", 0) + max(0, (agora - max(desde, inicio)).total_seconds())
    dias = int(segundos // 86400)
    return "Pronto para avaliar" if dias >= 7 else f"Fase de teste — Dia {dias+1} de 7"


def acompanhar(db, conta, grupo, ativo, agora=None):
    """Acumula períodos ativos. Guardamos transições feitas aqui ou observadas na Meta."""
    agora = agora or datetime.now(BRASILIA)
    chave = f"teste:{conta}:{grupo['id']}"
    registro = ler(db, chave)
    inicio = instante(grupo.get("start_time") or grupo.get("created_time"))
    if registro is None:
        registro = dict(ativo=ativo, acumulado=0, desde=inicio.isoformat() if ativo and inicio else None)
        salvar(db, chave, registro)
    elif registro["ativo"] != ativo:
        anterior = instante(registro["desde"])
        if anterior and inicio:
            registro["acumulado"] += max(0, (agora - max(anterior, inicio)).total_seconds())
        registro.update(ativo=ativo, desde=agora.isoformat() if ativo else None)
        salvar(db, chave, registro)
    return fase_teste(grupo, ativo, agora, registro)
