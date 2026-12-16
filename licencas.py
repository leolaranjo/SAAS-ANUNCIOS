import json
import os
import secrets
from datetime import datetime, timedelta

ARQUIVO_CLIENTES = "clientes.json"

PLANOS_DIAS = {
    "mensal": 30,
    "trimestral": 90,
    "semestral": 180,
    "anual": 365,
}


def carregar_clientes():
    if not os.path.exists(ARQUIVO_CLIENTES):
        return []
    with open(ARQUIVO_CLIENTES, "r", encoding="utf-8") as f:
        return json.load(f)


def salvar_clientes(clientes):
    with open(ARQUIVO_CLIENTES, "w", encoding="utf-8") as f:
        json.dump(clientes, f, ensure_ascii=False, indent=2)


def normalizar_account_id(account_id):
    limpo = account_id.strip()
    if not limpo:
        return ""
    return limpo if limpo.startswith("act_") else f"act_{limpo}"


def gerar_codigo(nome_cliente, plano, ad_account_id="", access_token="", *, codigo_personalizado=""):
    plano_limpo = plano.strip().lower()
    if plano_limpo not in PLANOS_DIAS:
        raise ValueError("Plano inválido. Use: mensal, trimestral, semestral ou anual.")

    dias_validade = PLANOS_DIAS[plano_limpo]
    prefixo = plano_limpo[:4].upper()
    clientes = carregar_clientes()
    existentes = {cliente["codigo"].upper() for cliente in clientes}
    codigo = "".join(codigo_personalizado.split()).upper()
    if codigo:
        if codigo in existentes:
            raise ValueError("Esse código já existe.")
    else:
        while True:
            codigo = f"LEO-{prefixo}-{secrets.token_hex(3).upper()}"
            if codigo not in existentes:
                break

    agora = datetime.now()
    vencimento = agora + timedelta(days=dias_validade)

    registro = {
        "cliente": nome_cliente.strip(),
        "plano": plano_limpo,
        "dias_validade": dias_validade,
        "codigo": codigo,
        "ad_account_id": normalizar_account_id(ad_account_id),
        "access_token": access_token.strip(),
        "ativo": True,
        "criado_em": agora.strftime("%Y-%m-%d %H:%M:%S"),
        "vence_em": vencimento.strftime("%Y-%m-%d %H:%M:%S"),
    }
    clientes.append(registro)
    salvar_clientes(clientes)
    return registro


def validar_codigo(codigo):
    codigo_limpo = codigo.strip().upper()
    clientes = carregar_clientes()
    agora = datetime.now()

    for c in clientes:
        if c["codigo"].upper() == codigo_limpo:
            if not c.get("ativo", True):
                return False, "Código bloqueado pelo produtor.", c
            vence_em = datetime.strptime(c["vence_em"], "%Y-%m-%d %H:%M:%S")
            if agora > vence_em:
                return False, f"Código vencido em {vence_em.strftime('%d/%m/%Y')}.", c
            dias_restantes = max(0, (vence_em - agora).days)
            return True, f"Ativo ({dias_restantes} dia(s) restantes).", c

    return False, "Código não encontrado.", None
