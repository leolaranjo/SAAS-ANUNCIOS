"""Segmentação geográfica brasileira para a API de anúncios."""
import json
from pathlib import Path
import re

from itsdangerous import Signer


# IBGE, BR_Pais_2024, simplificação de 0,0006 grau, cinco casas decimais.
# https://geoftp.ibge.gov.br/organizacao_do_territorio/malhas_territoriais/malhas_municipais/municipio_2024/Brasil/BR_Pais_2024.zip
INVALIDA = "Localização inválida. Remova a etiqueta e selecione novamente."


def indexar_fronteiras():
    # Agrupa as arestas por faixa de latitude para não varrer todo o país por pino.
    faixas = {}
    arquivo = Path(__file__).with_name("static") / "brasil.json"
    for poligono in json.loads(arquivo.read_text("utf8")):
        for anel in poligono:
            x, y = anel[-1]
            for u, v in anel:
                for faixa in range(int(min(y, v)), int(max(y, v)) + 1):
                    faixas.setdefault(faixa, []).append((x, y, u, v))
                x, y = u, v
    return faixas


FRONTEIRAS = indexar_fronteiras()


def dentro_brasil(lat, lon):
    if any(type(n) not in (float, int) or not -180 <= n <= 180 for n in (lat, lon)):
        return False
    dentro = False
    for x, y, u, v in FRONTEIRAS.get(int(lat), ()):
        if (v > lat) != (y > lat) and lon < (x-u)*(lat-v)/(y-v)+u:
            dentro = not dentro
    return dentro


def limpar_resultados(dados):
    locais = {}
    for item in dados:
        if not isinstance(item, dict) or item.get("country_code") != "BR":
            continue
        tipo, chave, nome = item.get("type"), str(item.get("key")), item.get("name")
        if tipo not in ("city", "region") or not re.fullmatch("[0-9]{1,30}", chave):
            continue
        if not isinstance(nome, str) or not nome.strip():
            continue
        local = dict(key=chave, name=nome.strip(), type=tipo, country_code="BR",
                     region=str(item.get("region") or "").strip())
        try:
            lat, lon = float(item["latitude"]), float(item["longitude"])
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                local.update(latitude=lat, longitude=lon)
        except (TypeError, KeyError, ValueError, OverflowError):
            pass
        locais[tipo, chave] = local
    return list(locais.values())


def assinador_local(secret, cliente, conta):
    return Signer(secret, salt=f"local-br:{cliente}:{conta}")


def identidade(item):
    dados = {k: v for k, v in item.items() if k not in ("radius", "assinatura")}
    # JSON.stringify envia -23.0 como -23. Normalize os números antes da assinatura.
    for campo in ("latitude", "longitude"):
        if campo in dados:
            valor = dados[campo]
            if type(valor) not in (float, int) or not -180 <= valor <= 180:
                raise ValueError(INVALIDA)
            dados[campo] = float(valor) if valor else 0.0
    try:
        return json.dumps(dados, sort_keys=True, separators=(",", ":")).encode()
    except RecursionError:
        raise ValueError(INVALIDA) from None


def raio(item, minimo):
    valor = item.get("radius")
    if type(valor) is not int or not minimo <= valor <= 80:
        raise ValueError(f"Escolha um raio de {minimo} a 80 km.")
    return dict(radius=valor, distance_unit="kilometer")


def montar_geo_locations(itens, assinador):
    if not isinstance(itens, list) or not itens:
        raise ValueError("Selecione pelo menos uma localização para anunciar.")
    if all(item == {"type": "country", "key": "BR"} for item in itens):
        return {"countries": ["BR"]}, "Brasil inteiro"
    geo, vistos, nomes = {}, {}, []
    for item in itens:
        if not isinstance(item, dict):
            raise ValueError(INVALIDA)
        tipo = item.get("type")
        if tipo == "country":
            raise ValueError("Use Brasil inteiro separadamente das outras localizações.")
        if tipo == "custom":
            lat, lon = item.get("latitude"), item.get("longitude")
            if set(item) != {"type", "latitude", "longitude", "radius"} or not dentro_brasil(lat, lon):
                raise ValueError("Posicione o pino dentro do Brasil.")
            grupo, chave = "custom_locations", (lat, lon)
            valor = dict(latitude=lat, longitude=lon, **raio(item, 1))
            nome = f"Pino {lat:.5f}, {lon:.5f}"
        elif tipo in ("region", "city"):
            assinatura = item.get("assinatura")
            if (not isinstance(assinatura, str) or not assinatura.isascii()
                    or not assinador.verify_signature(identidade(item), assinatura.encode())):
                raise ValueError(INVALIDA)
            chave, nome = item["key"], item["name"]
            valor = {"key": chave}
            if tipo == "city":
                grupo = "cities"
                valor.update(raio(item, 17))
                if item["region"]:
                    nome += " / " + item["region"]
            else:
                if "radius" in item:
                    raise ValueError(INVALIDA)
                grupo = "regions"
        else:
            raise ValueError(INVALIDA)
        if (grupo, chave) in vistos:
            if vistos[grupo, chave] != valor:
                raise ValueError("Remova localizações repetidas com raios diferentes.")
            continue
        vistos[grupo, chave] = valor
        geo.setdefault(grupo, []).append(valor)
        nomes.append(nome)
    return geo, nomes[0] if len(nomes) == 1 else f"{len(nomes)} localizações"


def areas_iguais(a, b):
    def assinatura(geo):
        resultado = []
        for grupo, itens in geo.items():
            if grupo == "location_types" or not itens:
                continue
            if grupo not in ("countries", "cities", "regions", "custom_locations"):
                raise ValueError
            for item in itens:
                if grupo == "countries":
                    resultado.append((grupo, item))
                elif grupo == "regions":
                    resultado.append((grupo, str(item["key"])))
                else:
                    local = (str(item["key"]) if grupo == "cities" else
                             (float(item["latitude"]), float(item["longitude"])))
                    resultado.append((grupo, local, float(item["radius"]), item["distance_unit"]))
        return sorted(resultado)

    try:
        return assinatura(a) == assinatura(b)
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
