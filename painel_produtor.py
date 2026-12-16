import os
from datetime import datetime
import requests
from dotenv import load_dotenv
from licencas import carregar_clientes, gerar_codigo, salvar_clientes

load_dotenv()

DEFAULT_TOKEN = os.getenv("META_ACCESS_TOKEN", "")
DEFAULT_ACCOUNT_ID = os.getenv("META_AD_ACCOUNT_ID", "")
API_VERSION = "v21.0"


def listar_clientes():
    clientes = carregar_clientes()
    agora = datetime.now()
    print("\n=== ABA DE CLIENTES (PRODUTOR) ===")
    if not clientes:
        print("Nenhum cliente cadastrado ainda.")
        return

    for idx, c in enumerate(clientes, start=1):
        vence = datetime.strptime(c["vence_em"], "%Y-%m-%d %H:%M:%S")
        vencido = agora > vence
        status = "BLOQUEADO" if not c.get("ativo", True) else ("VENCIDO" if vencido else "ATIVO")
        conta = c.get("ad_account_id") or "(usando .env)"
        print(
            f"{idx}. {c['cliente']} | Plano: {c['plano'].upper()} | Conta: {conta} | "
            f"Código: {c['codigo']} | Vence: {vence.strftime('%d/%m/%Y')} | Status: {status}"
        )


def alternar_bloqueio_cliente():
    listar_clientes()
    clientes = carregar_clientes()
    if not clientes:
        return
    try:
        num = int(input("\nNúmero do cliente para bloquear/desbloquear (0 cancela): ").strip())
        if num == 0:
            return
        alvo = clientes[num - 1]
        alvo["ativo"] = not alvo.get("ativo", True)
        salvar_clientes(clientes)
        estado = "DESBLOQUEADO" if alvo["ativo"] else "BLOQUEADO"
        print(f"Cliente '{alvo['cliente']}' agora está {estado}.")
    except (ValueError, IndexError):
        print("Opção inválida.")


def ver_campanhas_cliente():
    listar_clientes()
    clientes = carregar_clientes()
    if not clientes:
        return

    try:
        num = int(input("\nNúmero do cliente para ver campanhas (0 cancela): ").strip())
        if num == 0:
            return
        alvo = clientes[num - 1]
    except (ValueError, IndexError):
        print("Opção inválida.")
        return

    token = alvo.get("access_token") or DEFAULT_TOKEN
    account_id = alvo.get("ad_account_id") or DEFAULT_ACCOUNT_ID

    if not token or not account_id:
        print("Cliente sem Token/ID de conta configurado (e .env vazio).")
        return

    print(f"\n=== CAMPANHAS DE {alvo['cliente'].upper()} ({account_id}) ===")
    try:
        url_camp = f"https://graph.facebook.com/{API_VERSION}/{account_id}/campaigns"
        resp_camp = requests.get(
            url_camp,
            params={"fields": "id,name,status,daily_budget", "access_token": token},
            timeout=15,
        ).json()

        if "error" in resp_camp:
            print(f"Erro ao ler campanhas: {resp_camp['error']['message']}")
            return

        url_ins = f"https://graph.facebook.com/{API_VERSION}/{account_id}/insights"
        resp_ins = requests.get(
            url_ins,
            params={
                "level": "campaign",
                "date_preset": "last_7d",
                "fields": "campaign_id,spend",
                "access_token": token,
            },
            timeout=15,
        ).json()
        insights_por_id = {row.get("campaign_id"): row for row in resp_ins.get("data", [])}

        campanhas = resp_camp.get("data", [])
        if not campanhas:
            print("Nenhuma campanha encontrada nesta conta.")
            return

        for camp in campanhas:
            cid = camp.get("id")
            orc_dia = int(camp.get("daily_budget", 0)) / 100
            gasto = float(insights_por_id.get(cid, {}).get("spend", 0.0))
            print(
                f"- [{camp.get('status')}] {camp.get('name')} | "
                f"Orçamento/dia: R$ {orc_dia:.2f} | Gasto (7d): R$ {gasto:.2f}"
            )
    except requests.RequestException as e:
        print(f"Erro de conexão com a Meta: {e}")


def menu():
    while True:
        print("\n=== PAINEL DO PRODUTOR ===")
        print("1. Cadastrar cliente e gerar código (1, 3, 6 ou 12 meses)")
        print("2. Ver aba de clientes e vencimentos")
        print("3. Bloquear ou desbloquear acesso de cliente")
        print("4. Ver campanhas e resultados de um cliente")
        print("0. Sair")

        opcao = input("Escolha uma opção: ").strip()
        if opcao == "1":
            nome = input("Nome do cliente: ").strip()
            plano = input("Plano (mensal, trimestral, semestral, anual): ").strip()
            acc_id = input("ID da conta de anúncios (deixe vazio para usar .env): ").strip()
            tok = input("Token de acesso do cliente (deixe vazio para usar .env): ").strip()
            try:
                reg = gerar_codigo(nome, plano, acc_id, tok)
                print(
                    f"\nCódigo gerado: {reg['codigo']} | Plano: {reg['plano']} "
                    f"| Válido até: {reg['vence_em']}"
                )
            except ValueError as e:
                print(f"Erro: {e}")
        elif opcao == "2":
            listar_clientes()
        elif opcao == "3":
            alternar_bloqueio_cliente()
        elif opcao == "4":
            ver_campanhas_cliente()
        elif opcao == "0":
            break
        else:
            print("Opção inválida.")


if __name__ == "__main__":
    menu()
