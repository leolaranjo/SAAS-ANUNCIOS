import os
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import requests
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("META_ACCESS_TOKEN", "").strip()
ACCOUNT_ID = os.getenv("META_AD_ACCOUNT_ID", "").strip()
API_VERSION = "v21.0"
CENTAVO = Decimal("0.01")


class ErroMeta(Exception):
    pass


def consultar_meta(metodo, recurso="", **kwargs):
    conta = ACCOUNT_ID if ACCOUNT_ID.startswith("act_") else f"act_{ACCOUNT_ID}"
    url = f"https://graph.facebook.com/{API_VERSION}/{conta}{recurso}"
    try:
        resposta = requests.request(
            metodo, url, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=30, **kwargs
        )
        dados = resposta.json()
    except (requests.RequestException, ValueError):
        raise ErroMeta("Falha na conexão ou resposta inválida da Meta.") from None

    if not isinstance(dados, dict):
        raise ErroMeta("Resposta inválida da Meta.")
    if "error" in dados:
        erro = dados["error"]
        mensagem = erro.get("error_user_msg") or erro.get("message") or "Erro da Meta."
        raise ErroMeta(mensagem.replace(TOKEN, "[oculto]") if TOKEN else mensagem)
    if not resposta.ok:
        raise ErroMeta(f"A Meta retornou HTTP {resposta.status_code}.")
    return dados


def obter_conta():
    return consultar_meta("GET", params={"fields": "name,currency"})


def buscar_campanha_por_trilha(trilha):
    params = {"fields": "id,name,status"}
    while True:
        dados = consultar_meta("GET", "/campaigns", params=params)
        for campanha in dados.get("data", []):
            if trilha.casefold() in campanha.get("name", "").casefold():
                return campanha
        paginacao = dados.get("paging", {})
        if not paginacao.get("next"):
            return None
        cursor = paginacao.get("cursors", {}).get("after")
        if not cursor or cursor == params.get("after"):
            raise ErroMeta("Não foi possível consultar todas as campanhas.")
        params["after"] = cursor


def criar_campanha_pausada(trilha, valor_total, dias, modo_cobranca):
    orcamento_diario = (valor_total / dias).quantize(CENTAVO, rounding=ROUND_HALF_UP)
    if orcamento_diario < CENTAVO:
        raise ErroMeta("O orçamento diário arredondado precisa ser de pelo menos R$ 0,01.")

    data_inicio = datetime.now()
    data_fim = data_inicio + timedelta(days=dias)
    nome = f"ADV+ | {trilha} | {dias}d | R${valor_total:.2f} | {data_inicio:%d/%m}"
    campanha = consultar_meta(
        "POST",
        "/campaigns",
        data={
            "name": nome,
            "objective": "OUTCOME_SALES",
            "status": "PAUSED",
            "special_ad_categories": "[]",
            "daily_budget": int(orcamento_diario * 100),
        },
    )
    if not campanha.get("id"):
        raise ErroMeta("A Meta não retornou o ID. Confira o Gerenciador antes de repetir a criação.")

    print("\n[SUCESSO] Campanha criada em PAUSED.")
    print(f"Nome: {nome}")
    print(f"ID da campanha: {campanha['id']}")
    print(f"Pagamento informado: {modo_cobranca}")
    print(f"Valor total planejado: R$ {valor_total:.2f}")
    print(f"Orçamento diário enviado: R$ {orcamento_diario:.2f}")
    print(f"Janela de referência: {data_inicio:%d/%m/%Y} a {data_fim:%d/%m/%Y}")


def main():
    print("=== ROBÔ META ADS — CONFIGURADOR DE CAMPANHA (FASE 1) ===\n")
    if not TOKEN or not ACCOUNT_ID:
        print("[ERRO] Configure META_ACCESS_TOKEN e META_AD_ACCOUNT_ID no .env.")
        return

    trilha = input("1. Qual o público / trilha do criativo? ").strip() or "Geral"
    while True:
        try:
            valor = Decimal(input("2. Qual o valor total planejado em R$? ").strip().replace(",", "."))
            if valor.is_finite() and valor > 0:
                valor_total = valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)
                if valor_total > 0:
                    break
        except InvalidOperation:
            pass
        print("Digite um valor válido de pelo menos R$ 0,01, ex.: 150,50.")

    while True:
        try:
            dias = int(input("3. Por quantos dias você planeja rodar? ").strip())
            if dias > 0:
                datetime.now() + timedelta(days=dias)
                break
        except (ValueError, OverflowError):
            pass
        print("Digite um número inteiro válido de dias, ex.: 5.")

    print("\n4. Qual o modo de pagamento da conta?")
    print("   [1] Pré-pago (Pix)")
    print("   [2] Pós-pago (Cartão de crédito)")
    modos = {"1": "Pré-pago (Pix)", "2": "Pós-pago (Cartão de crédito)"}
    while (escolha := input("Escolha 1 ou 2: ").strip()) not in modos:
        print("Escolha uma das opções apresentadas.")

    try:
        conta = obter_conta()
        if conta.get("currency") != "BRL":
            raise ErroMeta("Este configurador usa valores em reais e exige uma conta em BRL.")
        print(f"\nConta conectada: {conta.get('name') or ACCOUNT_ID}")
        if escolha == "1":
            print("Confira o saldo pré-pago no Gerenciador de Anúncios antes de ativar.")

        campanha = buscar_campanha_por_trilha(trilha)
        if campanha:
            print(f"\n[AVISO] Campanha encontrada para '{trilha}': {campanha['name']} (ID: {campanha['id']}).")
            if input("Criar uma campanha separada? (s/n) ").strip().lower() != "s":
                print("Operação cancelada.")
                return

        criar_campanha_pausada(trilha, valor_total, dias, modos[escolha])
    except ErroMeta as erro:
        print(f"[ERRO] {erro}")


if __name__ == "__main__":
    main()
