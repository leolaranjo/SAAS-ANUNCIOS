import json
import campanhas as regras
from itsdangerous import URLSafeTimedSerializer, BadData
from contextlib import contextmanager
from threading import Lock
from decimal import Decimal, InvalidOperation
import logging
import secrets
from hmac import compare_digest
from banco_dados import conectar, criar_tabelas
from meta_cliente import detalhes_graph, link_pagamento, traduzir_erro_meta
from meus_anuncios import consultar_anuncios, mudar_status, FalhaAnuncio, ConfirmarAtivacao
from functools import wraps
import os
import re
import time
from pathlib import Path, PurePath
from localizacoes import areas_iguais, assinador_local, identidade, limpar_resultados, montar_geo_locations
from urllib.parse import quote, quote_plus, urlsplit
from uuid import uuid4
from datetime import date, datetime, timedelta, timezone
from flask import (
    Flask, abort, flash, g, get_flashed_messages, jsonify, make_response, redirect,
    render_template, render_template_string, request, session, url_for,
)
import requests
from dotenv import load_dotenv
from werkzeug.datastructures import MultiDict

from licencas import normalizar_account_id
from pagamento import CAMPOS as CAMPOS_PAGAMENTO, CachePagamento, classificar_pagamento

load_dotenv()

DEFAULT_TOKEN = os.getenv("META_ACCESS_TOKEN", "")
DEFAULT_ACCOUNT_ID = os.getenv("META_AD_ACCOUNT_ID", "")
DEFAULT_PAGE_ID = os.getenv("META_PAGE_ID", "").strip()
API_VERSION = "v24.0"

app = Flask(__name__)
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024

META_LOG = logging.getLogger("robo_meta_ads.meta_debug")
META_LOG.setLevel(logging.INFO)
META_LOG.propagate = False
if not META_LOG.handlers:
    META_LOG.addHandler(logging.FileHandler(Path(__file__).with_name("meta_debug.log"), encoding="utf-8", delay=True))

ETAPAS_META = ("Campanha", "Conjunto", "Upload", "Criativo", "Anúncio")

FORMATOS_IMAGEM = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
}
FORMATOS_VIDEO = {".mp4": "video/mp4", ".mov": "video/quicktime"}
OPCOES_CTA = {"SHOP_NOW": "Comprar Agora", "LEARN_MORE": "Saiba Mais", "GET_OFFER": "Obter Oferta"}
OBJETIVOS = {
    "whatsapp": ("Mensagens no WhatsApp", "Gerar conversas no WhatsApp Business", "WhatsApp"),
    "visita_perfil": ("Visitas ao Perfil", "Levar pessoas para o seu perfil do Instagram", "Perfil IG"),
    "venda_digital": ("Vender Produto Digital", "Conversões e vendas na sua página de vendas", "Vendas"),
}
EVENTOS = {
    "PURCHASE": "Compra",
    "INITIATE_CHECKOUT": "Iniciar Finalização de Compra",
    "LEAD": "Cadastro / Lead",
}

HTML_TEMPLATE = """
<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#101626">
  <meta name="referrer" content="strict-origin-when-cross-origin">
  <link rel="stylesheet" href="{{ url_for('static', filename='leaflet/leaflet.css') }}">
  <link rel="stylesheet" href="{{ url_for('static', filename='locais.css') }}">
  <title>Criar anúncio · Filareto Ads</title>
  <style>
    :root {
      color-scheme: light;
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      color: #151b31;
      background: #101626;
      --muted: #526078;
      --line: #dce3ee;
      --accent: #4745c7;
      --radius: 16px;
    }

    *, *::before, *::after { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100vh;
      background: radial-gradient(ellipse at 78% 0%, #263364 0%, transparent 47%),
                  linear-gradient(145deg, #101626 40%, #171c35);
    }
    .shell { width: min(1100px, calc(100% - 48px)); margin: auto; padding: 32px 0 54px; }
    .topbar, .brand, .section-title, .row-label, .submit, .summary-title {
      display: flex;
      align-items: center;
    }
    .topbar { justify-content: space-between; gap: 16px; margin-bottom: 26px; flex-wrap:wrap; color:white; }
    .topbar nav { display:flex; align-items:center; gap:16px; flex-wrap:wrap; font-size:.9rem; }
    .brand { gap: 11px; font-size: 1.35rem; font-weight: 800; letter-spacing: -.04em; white-space: nowrap; }
    .brand-mark, .section-icon, .notice-icon {
      display: grid;
      place-items: center;
      flex: none;
    }
    .brand-mark {
      width: 42px;
      height: 42px;
      border-radius: 13px;
      background: linear-gradient(145deg, #4175f2, #5039c3);
      box-shadow: 0 5px 14px #3437ad38;
    }
    .icon {
      display: inline-block;
      width: 20px;
      height: 20px;
      flex: none;
      fill: none;
      stroke: currentColor;
      stroke-width: 1.7;
      stroke-linecap: round;
      stroke-linejoin: round;
    }
    .symbols { position: absolute; width: 0; height: 0; overflow: hidden; }
    .workspace {
      overflow: clip;
      border: 1px solid #cdd6e8;
      border-radius: 22px;
      background: #fff;
      box-shadow: 0 24px 65px #05091566;
    }
    .intro { padding: 29px 32px 25px; border-bottom: 1px solid #e8edf5; }
    h1, h2, p, dl, dd { margin: 0; }
    h1 { font-size: clamp(1.65rem, 4vw, 2.25rem); letter-spacing: -.045em; line-height: 1.13; }
    .intro p { margin-top: 8px; color: var(--muted); line-height: 1.5; }
    .layout {
      display: grid;
      grid-template-columns: minmax(0, 1fr) minmax(250px, 340px);
      gap: 28px;
      padding: 28px 32px 32px;
      align-items: start;
    }
    .section-title { gap: 10px; margin-bottom: 20px; }
    h2 { font-size: 1rem; letter-spacing: -.015em; }
    .section-icon {
      width: 35px;
      height: 35px;
      background: #eeefff;
      border-radius: 10px;
      color: var(--accent);
    }
    form, .field { display: grid; min-width: 0; }
    form { gap: 17px; }
    .field { gap: 7px; align-content: start; }
    .field label, legend { font-size: .875rem; font-weight: 700; }
    .field > input, .field > select, .field > textarea {
      width: 100%;
      min-width: 0;
      min-height: 44px;
      padding: 10px 12px;
      border: 1px solid #ccd6e5;
      border-radius: 10px;
      color: inherit;
      background: #fbfcff;
      font: inherit;
      transition: border-color .16s, box-shadow .16s;
    }
    input::placeholder { color: #63728a; opacity: 1; }
    .field > input:hover, .field > select:hover, .field > textarea:hover { border-color: #96a6c1; }
    .field > input:focus, .field > select:focus, .field > textarea:focus {
      border-color: #5754d7;
      outline: none;
      box-shadow: 0 0 0 3px #e7e6ff;
    }
    :focus-visible { outline: 3px solid #6964e1; outline-offset: 3px; }
    .page-panel { display: grid; gap: 8px; padding: 12px; border: 1px solid var(--line); border-radius: 12px; }
    .exemplo, .advanced summary { color:#413bb6; font:650 .85rem system-ui; cursor:pointer; }
    .exemplo { justify-self:start; background:#efefff; border:0; border-radius:8px; padding:7px 11px; }
    .advanced select { width:100%; margin-top:6px; padding:10px; border:1px solid var(--line); border-radius:10px; }
    .advanced[open] summary { margin-bottom:12px; }
    #andamento { background:#eeeefe; border-radius:12px; padding:14px; color:#312b83; line-height:1.5; }
    .page-panel[hidden], .page-panel [hidden], .media-preview[hidden], .media-preview [hidden] { display: none; }
    .field > textarea { resize: vertical; }
    .field > input::file-selector-button {
      margin-right: 8px;
      padding: 5px 9px;
      border: 0;
      border-radius: 7px;
      color: var(--accent);
      background: #eeefff;
      font: inherit;
      cursor: pointer;
    }
    .media-preview { margin: 4px 0 0; }
    .media-preview img, .media-preview video {
      display: block;
      width: 100%;
      max-height: 240px;
      object-fit: contain;
      border-radius: 10px;
      background: #101626;
    }
    .media-preview figcaption { margin-top: 5px; font-size: .78rem; overflow-wrap: anywhere; }
    .summary .media-preview { margin-top: 16px; }
    .site-footer { padding-top: 19px; text-align: center; }
    .site-footer a { color: #bdcae8; font-size: .8rem; text-underline-offset: 3px; }
    .page-note { color: var(--muted); font-size: .8rem; }
    .page-detected {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 7px;
      padding: 7px 10px;
      border: 1px solid #a7debf;
      border-radius: 10px;
      background: #ecfbf3;
      color: #175a3e;
      font-size: .8rem;
    }
    .page-detected a { color: inherit; font-weight: 700; }
    .pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
    .chips { display: flex; flex-wrap: wrap; gap: 6px; }
    .chips[hidden] { display: none; }
    .chip {
      padding: 5px 10px;
      min-height: 30px;
      border: 1px solid var(--line);
      border-radius: 999px;
      background: #f5f7fc;
      color: #3e4b67;
      font: 650 .75rem/1.25 system-ui, sans-serif;
      cursor: pointer;
      transition: background .16s, border-color .16s;
    }
    .chip:hover, .chip[aria-pressed="true"] { background: #eeedff; border-color: #b0abf2; color: #3f3cad; }
    .audience {
      padding: 0 12px 12px;
      border: 1px solid var(--line);
      border-radius: 12px;
    }
    .audience legend { padding: 0 6px; }
    .objective-options { display: grid; gap: 8px; }
    .objective-option small { display: block; color: var(--muted); font-weight: 500; }
    .objective-fields { display: grid; gap: 8px; }
    .ad-cta {
      display: inline-block;
      margin-top: 12px;
      padding: 7px 10px;
      border: 1px solid #b5c5ff;
      border-radius: 8px;
      font-size: .8rem;
      font-weight: 700;
    }
    .audience-options {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(min(100%, 112px), 1fr));
      gap: 8px;
    }
    .audience-option {
      position: relative;
      display: flex;
      align-items: center;
      gap: 8px;
      min-height: 42px;
      padding: 8px 10px;
      border: 1px solid var(--line);
      border-radius: 10px;
      background: #fbfcff;
      font-size: .82rem;
      font-weight: 650;
      cursor: pointer;
      transition: background .16s, border-color .16s;
    }
    .audience-option:hover { border-color: #9592dc; }
    .audience-option input {
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      margin: 0;
      opacity: 0;
      cursor: pointer;
    }
    .audience-option .icon {
      width: 17px;
      height: 17px;
      color: #63728a;
    }
    .audience-option .tick { visibility: hidden; }
    .audience-option:has(input:checked) {
      border-color: #7973e5;
      background: #eeedff;
      color: #3f3cad;
    }
    .audience-option:has(input:checked) .icon { color: var(--accent); }
    .audience-option:has(input:checked) .tick { visibility: visible; }
    .audience-option:has(input:focus-visible) { outline: 3px solid #6964e1; outline-offset: 2px; }
    .location-detail { margin-top: 12px; }
    .location-detail[hidden] { display: none; }
    .audience-error { margin-top: 7px; color: #912730; font-size: .8rem; }
    fieldset { min-width: 0; margin: 0; }
    fieldset:not(.audience) { padding: 0; border: 0; }
    legend { margin-bottom: 7px; padding: 0; }
    .override strong, .override small { display: block; }
    .override strong { font-size: .85rem; }
    .override small { margin-top: 2px; color: var(--muted); font-size: .75rem; line-height: 1.4; }
    .override input { flex: none; margin: 0; accent-color: var(--accent); }
    .override {
      display: flex;
      align-items: center;
      gap: 10px;
      padding: 11px 12px;
      border: 1px solid #ebdfbc;
      border-radius: 11px;
      background: #fffbef;
      cursor: pointer;
    }
    .override .icon { color: #956511; }
    .submit {
      justify-content: center;
      gap: 9px;
      min-height: 48px;
      padding: 10px 16px;
      border: 0;
      border-radius: 11px;
      background: linear-gradient(105deg, #155ac9, #5140c7);
      color: #fff;
      box-shadow: 0 5px 13px #3e4bc235;
      font: 700 .9rem/1.3 system-ui, sans-serif;
      cursor: pointer;
      transition: filter .18s, box-shadow .18s;
    }
    .submit:hover:not(:disabled) { filter: brightness(1.12); box-shadow: 0 6px 17px #3e4bc24d; }
    .submit:disabled { cursor: wait; opacity: .78; }
    .spinner {
      display: none;
      width: 16px;
      height: 16px;
      border: 2px solid #ffffff70;
      border-top-color: white;
      border-radius: 50%;
      animation: spin .75s linear infinite;
    }
    form[aria-busy="true"] .spinner { display: inline-block; }
    form[aria-busy="true"] .submit .icon { display: none; }
    @keyframes spin { to { transform: rotate(360deg); } }
    .summary {
      padding: 21px;
      border: 1px solid #2d3a65;
      border-radius: var(--radius);
      background: radial-gradient(ellipse at top right, #303e76, transparent 66%), #171f38;
      color: #f6f8ff;
    }
    .summary-title { gap: 9px; margin-bottom: 21px; }
    .summary-title .icon { color: #b5c5ff; }
    @media (min-width: 721px) { .summary { position: sticky; top: 24px; } }
    .summary dt { color: #bdcae8; font-size: .8rem; font-weight: 600; }
    .summary dd { margin-top: 5px; font-size: .9rem; font-weight: 650; overflow-wrap: anywhere; }
    .summary .daily { font-size: clamp(1.45rem, 3vw, 1.95rem); font-variant-numeric: tabular-nums; letter-spacing: -.045em; }
    .summary dl > div + div { border-top: 1px solid #ffffff26; margin-top: 14px; padding-top: 14px; }
    .summary p { margin-top: 17px; color: #bdcae8; font-size: .75rem; line-height: 1.5; }
    .notice {
      display: flex;
      gap: 12px;
      margin: 24px 32px 0;
      padding: 14px 16px;
      border: 1px solid #a7debf;
      border-radius: 12px;
      background: #ecfbf3;
      color: #175a3e;
    }
    .notice.error { background: #fff1f2; border-color: #f0b9bf; color: #912730; }
    .notice.warning { background: #fff8e5; border-color: #e9d095; color: #754810; }
    .notice-icon { width: 24px; height: 24px; }
    .stage-list { display: grid; gap: 6px; margin: 12px 0 0; padding-left: 24px; }
    .stage-list li { font-size: .85rem; overflow-wrap: anywhere; }
    .notice p { margin-top: 5px; white-space: pre-line; overflow-wrap: anywhere; font-size: .875rem; line-height: 1.5; }
    @media (max-width: 840px) {
      .layout { grid-template-columns: minmax(0, 1fr) minmax(220px, 280px); gap: 20px; }
    }
    @media (max-width: 720px) {
      .shell { width: min(100% - 28px, 560px); padding-top: 20px; }
      .topbar { align-items: flex-start; flex-wrap: wrap; margin-bottom: 20px; }
      .intro, .layout { padding: 20px; }
      .layout { grid-template-columns: minmax(0, 1fr); }
      .notice { margin: 18px 20px 0; }
      .pair { grid-template-columns: minmax(0, 1fr); }
    }
    @media (max-width: 380px) {
    }
    @media (prefers-reduced-motion: reduce) {
      *, *::before, *::after { animation: none !important; transition: none !important; }
    }
  </style>
</head>
<body>
  <svg class="symbols" xmlns="http://www.w3.org/2000/svg" aria-hidden="true" focusable="false">
    <symbol id="sliders" viewBox="0 0 24 24"><path d="M4 7h4m4 0h8M4 17h8m4 0h4M8 4v6m8 4v6"/></symbol>
    <symbol id="chart" viewBox="0 0 24 24"><path d="M4 4v16h16M8 15l4-4 3 2 5-6"/></symbol>
    <symbol id="alert" viewBox="0 0 24 24"><path d="M12 3 2 21h20L12 3Zm0 7v4m0 3h.01"/></symbol>
    <symbol id="check" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/></symbol>
    <symbol id="arrow" viewBox="0 0 24 24"><path d="M4 12h15m-6-6 6 6-6 6"/></symbol>
  </svg>

  <div class="shell">
    <header class="topbar">
    {% include 'marca.html' %}
    <nav>
      <span style="margin-right:auto">{{ g.nome }}
        {% if g.cliente %} · {{ 'Válido até ' ~ (g.cliente.expira_em|data_br) if g.cliente.expira_em else 'Vitalício' }}{% endif %}
      </span>
      {% if session.is_admin %}<a style="color:white" href="/admin">Voltar ao painel</a>{% endif %}
      {% if g.cliente %}<a style="color:white;font-weight:700" href="{{ url_for('meus_anuncios') }}">Meus Anúncios</a>{% endif %}
      <a style="color:white;padding:6px 12px;border:1px solid #ffffff60;border-radius:8px" href="/logout">Sair</a>
    </nav>
    </header>

    <main class="workspace">
      <div class="intro">
        <h1>Criar anúncio</h1>
        <p>Escolha seu objetivo, diga onde quer aparecer e envie seu vídeo ou imagem. Nós cuidamos da parte técnica.</p>
      </div>

      {% if mensagem %}
        <section class="notice{% if is_erro %} error{% endif %}" role="{{ 'alert' if is_erro else 'status' }}">
          <span class="notice-icon">
            <svg class="icon" aria-hidden="true"><use href="{{ '#alert' if is_erro else '#check' }}"/></svg>
          </span>
          <div>
            <h2>{{ 'Criação do anúncio incompleta' if etapas else 'Não foi possível criar o anúncio' }}</h2>
            <p>{{ mensagem }}</p>
            {% if relatorio %}{% include "relatorio.html" %}{% endif %}
            {% if detalhes_meta %}
              <details><summary>Ver detalhes técnicos</summary>
                <pre style="white-space:pre-wrap;overflow-wrap:anywhere">{{ detalhes_meta }}</pre>
              </details>
            {% endif %}
            {% if etapas %}
              <ol class="stage-list" aria-label="Etapas de criação na Meta">
                {% for nome, etapa in etapas.items() %}
                  <li><strong>{{ nome }}</strong> · {{ etapa.status }}{% if etapa.id %} · ID: <code>{{ etapa.id }}</code>{% endif %}</li>
                {% endfor %}
              </ol>
            {% endif %}
          </div>
        </section>
      {% endif %}

      {% if url_recarga %}<div style="padding:0 5%">{% include "recarga.html" %}</div>{% endif %}
      <div class="layout">
        <section aria-labelledby="details-title">
          <div class="section-title">
            <span class="section-icon"><svg class="icon" aria-hidden="true"><use href="#sliders"/></svg></span>
            <h2 id="details-title">Monte seu anúncio</h2>
          </div>

          <form method="post" enctype="multipart/form-data" id="campaign-form">
            <input type="hidden" name="codigo" value="{{ g.codigo }}">
            {% set objetivo_ativo = form.objetivo if form.objetivo in form.objetivos else 'whatsapp' %}
            <fieldset class="audience">
              <legend>O que você quer conseguir?</legend>
              <div class="objective-options">
                {% for chave, (rotulo, descricao, curto) in form.objetivos.items() %}
                  <label class="audience-option objective-option">
                    <input type="radio" name="objetivo" value="{{ chave }}" data-label="{{ rotulo }}" required{% if objetivo_ativo == chave %} checked{% endif %}>
                    <svg class="icon" viewBox="0 0 24 24" aria-hidden="true">
                      <circle cx="12" cy="12" r="9"/>
                      <path class="tick" d="m7 12 3 3 7-7"/>
                    </svg>
                    <span>{{ rotulo }}<small>{{ descricao }}</small></span>
                  </label>
                {% endfor %}
              </div>
            </fieldset>

            <fieldset class="audience" id="poder">
              <legend>Poder de compra</legend>
              {% for chave, nome in (("baixo","Baixo"),("medio","Médio"),("alto","Alto")) %}
                <label style="display:block;padding:8px 0"><input type="checkbox" name="poder" value="{{ chave }}" {% if chave in form.poder %}checked{% endif %}> {{ nome }} poder de compra</label>
              {% endfor %}
              <small>As opções separam campanhas e orçamentos para a Meta aprender com cada perfil. A região no mapa e o que você fala no início do vídeo ajudam a atrair o público certo.</small>
            </fieldset>
            {% include "locais.html" %}
            <small>Se aproveitarmos um grupo de anúncios existente, ele manterá a segmentação e o prazo atuais. Mudanças de orçamento exigem confirmação. O valor diário pode ser compartilhado entre anúncios.</small>

            <div class="pair">
              <div class="field">
                <label for="orcamento_diario">Quanto investir por dia (R$)</label>
                <input id="orcamento_diario" type="number" step="0.01" min="1" name="orcamento_diario" value="{{ form.orcamento_diario }}" placeholder="30,00" inputmode="decimal" required>
              </div>
              <div class="field">
                <label for="dias">Por quantos dias? — opcional, você pode pausar quando quiser em Meus Anúncios</label>
                <input id="dias" type="number" min="1" name="dias" value="{{ form.dias }}" placeholder="Sem data de término" inputmode="numeric">
                <div class="chips" id="dias-chips" role="group" aria-label="Atalhos de duração em dias" hidden>
                  {% for dias in (3, 5, 7, 15, 30) %}
                    <button class="chip" type="button" data-target="dias" data-value="{{ dias }}" aria-pressed="false">{{ dias }}d</button>
                  {% endfor %}
                </div>
              </div>
            </div>

            <section class="page-panel" id="page-panel" aria-labelledby="creative-title" hidden>
              <h2 id="creative-title">Qual Página vai aparecer no anúncio?</h2>
              <div class="field" id="page-manual" hidden>
                <label for="page_id">ID da Página do Facebook</label>
                <input type="text" id="page_id" name="page_id" inputmode="numeric" value="{{ form.page_id }}" data-default="{{ form.default_page_id }}" aria-describedby="page-note">
              </div>
              <div class="field" id="page-options" hidden>
                <label for="page-select">Página do Facebook</label>
                <select id="page-select"></select>
              </div>
              <p class="page-note" id="page-note" role="status">Consultando as Páginas disponíveis…</p>
              <button type="button" class="exemplo" id="page-retry" hidden>Tentar novamente</button>
            </section>

            <section class="page-panel" aria-labelledby="media-title">
              <h2 id="media-title">Vídeos do anúncio</h2>
              <small>Recomendado: envie de 2 a 4 vídeos diferentes (varie o gancho ou o ângulo — não repita o mesmo vídeo) para a Meta testar juntos no mesmo período e priorizar o que gera mensagens mais baratas.</small>
              <div id="videos" style="display:grid;gap:12px;min-width:0">
              <div class="page-panel video-item">
              <strong>Vídeo 1</strong>
              <div class="field">
                <label for="criativo_arquivo">Arquivo de vídeo</label>
                <input id="criativo_arquivo" type="file" name="criativo_arquivo" accept=".mp4,.mov" aria-describedby="media-help" required>
                <p class="page-note" id="media-help">MP4 ou MOV. Até 100 MB no total, incluindo a capa.</p>
              </div>
              <div class="field" id="video-cover" hidden>
                <label for="capa_video">Capa do vídeo (opcional — se vazio, usa a miniatura automática da Meta)</label>
                <input id="capa_video" type="file" name="capa_video" accept=".jpg,.jpeg,.png,.webp" disabled>
              </div>
              <figure class="media-preview" data-media-preview hidden>
                <video controls muted playsinline preload="metadata" aria-label="Prévia do vídeo do anúncio" hidden></video>
                <figcaption></figcaption>
                <span class="ad-cta" data-cta-preview></span>
              </figure>
              <div class="field">
                <label for="titulo_anuncio">Título do anúncio</label>
                <button type="button" class="exemplo" id="exemplo">Usar texto de exemplo</button>
                <input id="titulo_anuncio" required name="titulo_anuncio" value="{{ form.titulo_anuncio }}">
              </div>
              <div class="field">
                <label for="texto_principal">Texto principal</label>
                <textarea id="texto_principal" required name="texto_principal" rows="3">{{ form.texto_principal }}</textarea>
              </div>
              <button type="button" class="exemplo remover" hidden>Remover vídeo</button>
              </div>
              </div>
              <button type="button" class="exemplo" id="adicionar-video">+ Adicionar outro vídeo</button>
              <div class="objective-fields" data-objective="whatsapp"{% if objetivo_ativo != 'whatsapp' %} hidden{% endif %}>
                <details class="advanced">
                  <summary>Configurações avançadas</summary>
                  <label for="whatsapp_modo">Como abrir o WhatsApp</label>
                  <select id="whatsapp_modo" name="whatsapp_modo">
                    <option value="api_oficial">WhatsApp Business conectado à Página</option>
                    <option value="link_direto"{% if form.whatsapp_modo == 'link_direto' %} selected{% endif %}>Link direto para o número informado</option>
                  </select>
                </details>
                <div class="field">
                  <label for="whatsapp_numero">Número do WhatsApp — opcional, usa o vinculado à Página</label>
                  <input id="whatsapp_numero" name="whatsapp_numero" type="tel" value="{{ form.whatsapp_numero }}" placeholder="+55 11 99999-9999">
                </div>
              </div>
              <div class="objective-fields" data-objective="visita_perfil"{% if objetivo_ativo != 'visita_perfil' %} hidden{% endif %}>
                <div class="field">
                  <label for="instagram_usuario">Perfil do Instagram</label>
                  <input id="instagram_usuario" name="instagram_usuario" value="{{ form.instagram_usuario }}" placeholder="@seuperfil"{% if objetivo_ativo == 'visita_perfil' %} required{% else %} disabled{% endif %}>
                </div>
              </div>
              <div class="objective-fields" data-objective="venda_digital"{% if objetivo_ativo != 'venda_digital' %} hidden{% endif %}>
                <div class="field">
                  <label for="link_destino">Link da página de vendas ou de pagamento</label>
                  <input id="link_destino" name="link_destino" type="url" value="{{ form.link_destino }}" placeholder="https://seusite.com/oferta"{% if objetivo_ativo == 'venda_digital' %} required{% else %} disabled{% endif %}>
                </div>
                <p class="page-note">O Pixel da Meta ajuda a acompanhar compras e cadastros no seu site. Se ainda não tiver um, você pode anunciar para receber visitas.</p>
                <div class="field" id="pixel-manual">
                  <label for="pixel_id">Pixel da Meta</label>
                  <input id="pixel_id" name="pixel_id" inputmode="numeric" value="{{ form.pixel_id }}" aria-describedby="pixel-note"{% if objetivo_ativo != 'venda_digital' %} disabled{% endif %}>
                </div>
                <div class="field" id="pixel-options" hidden>
                  <label for="pixel-select">Pixel da Meta</label>
                  <select id="pixel-select"></select>
                </div>
                <div class="page-detected" id="pixel-detected" hidden>
                  <svg class="icon" aria-hidden="true"><use href="#check"/></svg>
                  <span>Pixel detectado: <strong id="pixel-name"></strong></span>
                  <a href="#pixel_id" id="pixel-edit">Alterar</a>
                </div>
                <p class="page-note" id="pixel-note" role="status"></p>
                <label class="override">
                  <input type="checkbox" name="sem_pixel" value="1"{% if form.sem_pixel %} checked{% endif %}>
                  <span>Anunciar sem Pixel para receber visitas no site</span>
                </label>
                <div class="field">
                  <label for="evento_conversao">Qual ação você quer que as pessoas façam no site?</label>
                  <select id="evento_conversao" name="evento_conversao">
                    {% for id, rotulo in form.eventos.items() %}
                      <option value="{{ id }}"{% if form.evento_conversao == id %} selected{% endif %}>{{ rotulo }}</option>
                    {% endfor %}
                  </select>
                </div>
                <div class="field">
                  <label for="cta">Texto do botão do anúncio</label>
                  <select id="cta" name="cta">
                    {% for id, rotulo in form.opcoes_cta.items() %}
                      <option value="{{ id }}"{% if form.cta == id %} selected{% endif %}>{{ rotulo }}</option>
                    {% endfor %}
                  </select>
                </div>
              </div>
            </section>

            <div class="field">
              <label for="status_publicacao">Status ao publicar</label>
              <select id="status_publicacao" name="status_publicacao" aria-describedby="aviso-publicacao">
                <option value="PAUSED"{% if form.status_publicacao != 'ACTIVE' %} selected{% endif %}>Criar pausada (Recomendado)</option>
                <option value="ACTIVE"{% if form.status_publicacao == 'ACTIVE' %} selected{% endif %}>Publicar ativa (No ar)</option>
              </select>
              <small id="aviso-publicacao">Sem prazo, um novo conjunto poderá continuar gerando gastos até a pausa. Ative apenas quando estiver pronto.</small>
            </div>

            <section aria-live="polite" style="background:#f1f6ff;color:#182241;border:1px solid #ccdaf4;border-radius:14px;padding:16px;line-height:1.6">
              <strong>Resumo do investimento</strong>
              <div id="investimento-dia"></div>
              <div id="investimento-prazo"></div>
              <strong id="investimento-pausa" hidden>Gasto inicial: R$ 0 (será criado pausado para você ativar quando quiser)</strong>
              <div><small>Estimativa para um novo conjunto. A programação de conjuntos reutilizados é mantida. Confira a verba antes de publicar.</small></div>
            </section>
            {% include "orientacao.html" %}
            <input type="hidden" name="confirmacao_verba" id="confirmacao-verba">
            <div id="verificacao" role="alert" style="white-space:pre-line;color:#842536" hidden></div>
            <p id="andamento" role="status" class="page-note" hidden></p>
            <button class="submit" type="submit">
              <span class="spinner" aria-hidden="true"></span>
              <span id="submit-label">Criar anúncio</span>
              <svg class="icon" aria-hidden="true"><use href="#arrow"/></svg>
            </button>
          </form>
        </section>

        <aside class="summary" aria-labelledby="summary-title">
          <div class="summary-title">
            <svg class="icon" aria-hidden="true"><use href="#chart"/></svg>
            <h2 id="summary-title">Resumo do seu anúncio</h2>
          </div>
          <dl aria-live="polite">
            <div><dt>Objetivo</dt><dd id="objective-preview">—</dd></div>
            <div><dt>Destino</dt><dd id="destination-preview">—</dd></div>
            <div><dt>Localização</dt><dd id="location-preview">—</dd></div>
            <div>
              <dt>Orçamento diário informado</dt>
              <dd class="daily" id="daily-preview">—</dd>
            </div>
            <div>
              <dt>Prazo para um novo grupo</dt>
              <dd id="date-preview">—</dd>
            </div>
          </dl>
          <p>O pagamento dos anúncios é cobrado direto na sua conta da Meta (saldo ou cartão cadastrado lá).</p>
          <figure class="media-preview" data-media-preview hidden>
            <video controls muted playsinline preload="metadata" aria-label="Resumo do vídeo do anúncio" hidden></video>
            <figcaption></figcaption>
          </figure>
          <span class="ad-cta" data-cta-preview></span>
        </aside>
      </div>
    </main>

  </div>

  <script src="{{ url_for('static', filename='leaflet/leaflet.js') }}"></script>
  <script src="{{ url_for('static', filename='locais.js') }}"></script>
  <script>
    const form = document.querySelector('#campaign-form');
    const dailyBudget = form.elements.orcamento_diario;
    const days = form.elements.dias;
    const chips = form.querySelectorAll('.chip');
    const creativeFile = document.getElementById('criativo_arquivo');
    const videoCover = form.elements.capa_video;
    const coverField = document.querySelector('#video-cover');
    const mediaPreviews = document.querySelectorAll('[data-media-preview]');
    const imageExtension = /[.](jpg|jpeg|png|webp)$/i;
    const videoExtension = /[.](mp4|mov)$/i;
    let mediaUrl;
    let coverUrl;

    function updateMediaPreview() {
      const file = creativeFile.files[0];
      const isVideo = Boolean(file && videoExtension.test(file.name));
      const cover = isVideo ? videoCover.files[0] : null;
      const supportedCover = Boolean(cover && imageExtension.test(cover.name));
      coverField.hidden = !isVideo;
      videoCover.disabled = !isVideo;
      const tooLarge = (file?.size || 0) + (cover?.size || 0) >= 100 * 1024 * 1024;
      creativeFile.setCustomValidity(
        file && !isVideo ? 'Selecione um vídeo MP4 ou MOV.' :
        tooLarge ? 'O envio deve ter até 100 MB no total.' : ''
      );
      videoCover.setCustomValidity(cover && !supportedCover ? 'Selecione uma imagem JPG, JPEG, PNG ou WEBP.' : '');
      for (const name of ['titulo_anuncio', 'texto_principal']) {
        document.getElementById(name).required = true;
      }

      if (mediaUrl) URL.revokeObjectURL(mediaUrl);
      if (coverUrl) URL.revokeObjectURL(coverUrl);
      mediaUrl = isVideo ? URL.createObjectURL(file) : '';
      coverUrl = supportedCover ? URL.createObjectURL(cover) : '';
      for (const preview of mediaPreviews) {
        const video = preview.querySelector('video');
        preview.hidden = !mediaUrl;
        video.hidden = !isVideo;
        if (isVideo) video.src = mediaUrl;
        else video.removeAttribute('src');
        if (coverUrl) video.poster = coverUrl;
        else video.removeAttribute('poster');
        video.load();
        preview.querySelector('figcaption').textContent = file ? file.name : '';
      }
    }

    creativeFile.addEventListener('change', updateMediaPreview);
    videoCover.addEventListener('change', updateMediaPreview);
    window.addEventListener('pageshow', updateMediaPreview);

    const license = form.elements.codigo;
    const pixelId = form.elements.pixel_id;
    const pixelManual = document.querySelector('#pixel-manual');
    const pixelOptions = document.querySelector('#pixel-options');
    const pixelSelect = document.querySelector('#pixel-select');
    const pixelDetected = document.querySelector('#pixel-detected');
    const pixelNote = document.querySelector('#pixel-note');
    let pixelMode = 'manual';
    let pixelRequest;

    function instagramHandle(value) {
      return value.trim().replace(/^@+/, '').replace(/\\s+/g, '');
    }

    function updateObjective() {
      const selected = form.querySelector('input[name="objetivo"]:checked');
      const objective = selected.value;
      const withoutPixel = form.elements.sem_pixel.checked;
      for (const section of form.querySelectorAll('[data-objective]')) {
        section.hidden = section.dataset.objective !== objective;
      }
      const instagram = form.elements.instagram_usuario;
      const sales = objective === 'venda_digital';
      instagram.disabled = objective !== 'visita_perfil';
      instagram.required = !instagram.disabled;
      form.elements.whatsapp_modo.disabled = objective !== 'whatsapp';
      const direct = objective === 'whatsapp' && form.elements.whatsapp_modo.value === 'link_direto';
      form.elements.whatsapp_numero.disabled = objective !== 'whatsapp';
      form.elements.whatsapp_numero.required = direct;
      document.querySelector('label[for="whatsapp_numero"]').textContent = direct
        ? 'Número do WhatsApp com DDD (Brasil)'
        : 'Número do WhatsApp — opcional, usa o vinculado à Página';
      form.elements.link_destino.disabled = !sales;
      form.elements.link_destino.required = sales;
      form.elements.sem_pixel.disabled = !sales;
      form.elements.cta.disabled = !sales;
      form.elements.evento_conversao.disabled = !sales || withoutPixel;
      pixelId.disabled = !sales || withoutPixel;
      pixelId.required = sales && !withoutPixel && pixelMode === 'manual';
      pixelManual.hidden = withoutPixel || pixelMode !== 'manual';
      pixelOptions.hidden = withoutPixel || pixelMode !== 'select';
      pixelDetected.hidden = withoutPixel || pixelMode !== 'detected';
      pixelSelect.disabled = !sales || withoutPixel || pixelMode !== 'select';
      pixelNote.hidden = withoutPixel || pixelMode !== 'manual';

      let destination;
      let cta;
      if (objective === 'whatsapp') {
        const number = form.elements.whatsapp_numero.value.trim();
        destination = number ? 'WhatsApp · ' + number : 'WhatsApp vinculado à Página';
        if (direct) destination = 'wa.me · ' + (number || 'Informe o número com DDD');
        cta = direct ? 'Entre em contato' : 'Enviar mensagem no WhatsApp';
      } else if (objective === 'visita_perfil') {
        const user = instagramHandle(instagram.value);
        destination = user ? '@' + user : 'Perfil do Instagram';
        cta = 'Acessar perfil do Instagram';
      } else {
        destination = form.elements.link_destino.value.trim() || 'Página de vendas / checkout';
        cta = form.elements.cta.selectedOptions[0].textContent;
      }
      document.querySelector('#objective-preview').textContent = selected.dataset.label;
      document.querySelector('#destination-preview').textContent = destination;
      for (const preview of document.querySelectorAll('[data-cta-preview]')) preview.textContent = cta;
    }

    {% include "erro_meta.js" %}
    async function findPixels(code) {
      pixelRequest?.abort();
      const controller = new AbortController();
      pixelRequest = controller;
      pixelNote.textContent = 'Buscando Pixels da conta…';
      try {
        const response = await fetch({{ url_for('api_pixels')|tojson }}, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ codigo: code }),
          signal: controller.signal
        });
        if (response.status === 401) {
          window.location.replace('/login');
          return;
        }
        const result = await response.json();
        if (pixelRequest !== controller || license.value.trim() !== code) return;
        if (result.detalhes) {
          pixelMode = 'manual';
          mostrarErroMeta(pixelNote, result);
          updateObjective();
          return;
        }
        if (!response.ok || !result.ok) throw new Error('Falha na busca de Pixels');
        const pixels = result.pixels;
        if (pixels.length === 1 && (!pixelId.value || pixelId.value === pixels[0].id)) {
          pixelId.value = pixels[0].id;
          document.querySelector('#pixel-name').textContent = pixels[0].name;
          pixelMode = 'detected';
        } else if (pixels.length > 1 && (!pixelId.value || pixels.some(pixel => pixel.id === pixelId.value))) {
          pixelSelect.replaceChildren(...pixels.map(pixel => new Option(pixel.name, pixel.id)));
          pixelSelect.value = pixelId.value || pixels[0].id;
          pixelId.value = pixelSelect.value;
          pixelMode = 'select';
        } else {
          pixelMode = 'manual';
          pixelNote.textContent = pixels.length ? 'O ID informado foi mantido.' : 'Nenhum Pixel encontrado. Informe o ID ou selecione a opção sem Pixel.';
        }
      } catch (error) {
        if (pixelRequest !== controller || controller.signal.aborted) return;
        pixelMode = 'manual';
        pixelNote.textContent = 'Não foi possível buscar os Pixels. Informe o ID ou selecione a opção sem Pixel.';
      }
      updateObjective();
    }

    pixelSelect.addEventListener('change', () => { pixelId.value = pixelSelect.value; });
    document.querySelector('#pixel-edit').addEventListener('click', (event) => {
      event.preventDefault();
      pixelMode = 'manual';
      pixelNote.textContent = '';
      updateObjective();
      pixelId.focus();
    });
    form.elements.instagram_usuario.addEventListener('blur', (event) => {
      event.target.value = instagramHandle(event.target.value);
      updateObjective();
    });
    const pageId = form.elements.page_id;
    const pageManual = document.querySelector('#page-manual');
    const pageOptions = document.querySelector('#page-options');
    const pageSelect = document.querySelector('#page-select');
    const pagePanel = document.querySelector('#page-panel');
    const pageNote = document.querySelector('#page-note');
    const pageRetry = document.querySelector('#page-retry');
    async function findPages() {
      pageRetry.hidden = true;
      pageNote.textContent = 'Consultando as Páginas disponíveis…';
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 18000);
      try {
        const response = await fetch({{ url_for('api_paginas')|tojson }}, {
          method:'POST', signal:controller.signal
        });
        if (response.status === 401) return window.location.replace('/login');
        const result = await response.json();
        if (result.detalhes) {
          pagePanel.hidden = pageRetry.hidden = false;
          mostrarErroMeta(pageNote, result);
          return;
        }
        if (response.ok && result.ok) {
          if (result.default_page_id || result.pages.length === 1) {
            pageId.value = result.default_page_id || result.pages[0].id;
            pagePanel.hidden = true;
            return;
          }
          if (result.pages.length > 1) {
            pageSelect.replaceChildren(new Option('Escolha uma Página', ''),
              ...result.pages.map(page => new Option(page.name, page.id)));
            pageSelect.value = pageId.value || '';
            pageId.value = pageSelect.value;
            pageSelect.required = true;
            pageManual.hidden = true;
            pageOptions.hidden = false;
            pagePanel.hidden = false;
            pageNote.textContent = 'Escolha a Página da sua empresa.';
            return;
          }
        }
      } catch {
        // Em caso de falha, mantenha os dados preenchidos e ofereça nova consulta.
      } finally { clearTimeout(timer); }
      pagePanel.hidden = false;
      pageRetry.hidden = false;
      {% if g.cliente %}
      pageNote.textContent = 'Não encontramos uma Página para sua conta. Tente novamente ou peça ao suporte para configurar a Página da sua empresa.';
      {% else %}
      pageManual.hidden = false;
      pageId.required = true;
      pageNote.textContent = 'Não encontramos a Página automaticamente. Informe o ID ou tente novamente.';
      {% endif %}
    }
    pageRetry.onclick = findPages;
    pageSelect.addEventListener('change', () => { pageId.value = pageSelect.value; });
    if (!pageId.dataset.default) findPages();
    findPixels(license.value.trim());

    const exemplos = {
      whatsapp: ['Fale com a gente pelo WhatsApp', 'Quer saber mais sobre nossos serviços? Envie uma mensagem e vamos ajudar você a escolher a melhor opção.'],
      visita_perfil: ['Conheça nosso trabalho', 'Visite nosso perfil para ver novidades, dicas e exemplos do que fazemos.'],
      venda_digital: ['Descubra o que você vai aprender', 'Conheça o conteúdo, veja como funciona e escolha se este produto é para você.']
    };
    document.querySelector('#exemplo').onclick = () => {
      const titulo = document.getElementById('titulo_anuncio');
      const texto = document.getElementById('texto_principal');
      const [t, p] = exemplos[form.elements.objetivo.value];
      if (titulo.value.trim() && texto.value.trim()) {
        if (!confirm('Substituir o título e o texto que você escreveu pelo exemplo?')) return;
        titulo.value = t;
        texto.value = p;
      } else {
        if (!titulo.value.trim()) titulo.value = t;
        if (!texto.value.trim()) texto.value = p;
      }
      titulo.focus();
    };

    const submit = form.querySelector('[type="submit"]');
    const submitLabel = document.querySelector('#submit-label');
    const publicationStatus = form.elements.status_publicacao;
    function updateSubmitLabel() {
      submitLabel.textContent = publicationStatus.value === 'ACTIVE'
        ? 'Publicar anúncio ativo' : 'Criar anúncio pausado';
    }
    publicationStatus.addEventListener('change', updateSubmitLabel);
    updateSubmitLabel();
    const dailyPreview = document.querySelector('#daily-preview');
    const datePreview = document.querySelector('#date-preview');
    const money = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' });
    const date = new Intl.DateTimeFormat('pt-BR', {timeZone:'America/Sao_Paulo'});

    function updatePreview() {
      updateObjective();
      const duration = days.valueAsNumber;
      const amount = dailyBudget.valueAsNumber;
      const validDays = Number.isInteger(duration) && duration > 0;
      dailyPreview.textContent = amount > 0 && Number.isFinite(amount)
        ? money.format(amount) + '/dia' : '—';

      const start = new Date();
      const end = new Date(start);
      if (validDays) end.setTime(start.getTime() + duration * 86400000);
      const validAmount = dailyBudget.validity.valid && Number.isFinite(amount);
      document.getElementById('investimento-dia').textContent = validAmount
        ? 'Orçamento diário: ' + money.format(amount) : 'Informe um orçamento diário válido.';
      let prazo = 'Prazo inválido';
      if (validDays && Number.isFinite(end.getTime()) && end.getUTCFullYear() <= 9999) {
        const total = Math.round(amount * 100) * duration / 100;
        prazo = (validAmount ? 'Teto máximo estimado: ' + money.format(total) + '. ' : '') +
          'O anúncio para sozinho em ' + date.format(end) + '.';
      } else if (!days.value && !days.validity.badInput) {
        prazo = 'Sem data de término, o anúncio roda continuamente até ser pausado em “Meus Anúncios”.';
      }
      document.getElementById('investimento-prazo').textContent = prazo;
      document.getElementById('investimento-pausa').hidden = publicationStatus.value !== 'PAUSED';
      datePreview.textContent = validDays && Number.isFinite(end.getTime())
        ? 'Hoje (' + date.format(start) + ') a ' + date.format(end)
        : days.value || days.validity.badInput ? 'Prazo inválido' : 'Sem data de término';

      for (const chip of chips) {
        const current = form.elements[chip.dataset.target].value.trim();
        chip.setAttribute('aria-pressed', String(current === chip.dataset.value));
      }
    }

    for (const chip of chips) {
      chip.addEventListener('click', () => {
        const field = form.elements[chip.dataset.target];
        field.value = chip.dataset.value;
        updatePreview();
      });
    }
    for (const group of form.querySelectorAll('.chips')) group.hidden = false;
    form.addEventListener('input', updatePreview);
    form.addEventListener('change', updatePreview);
    {% include "lote.js" %}
    window.addEventListener('pageshow', () => {
      document.querySelector('#andamento').hidden = true;
      submit.disabled = false;
      updateSubmitLabel();
      form.removeAttribute('aria-busy');
      updatePreview();
    });
    updatePreview();
  </script>
</body>
</html>
"""


ACESSOS_HTML = """
<!doctype html><html lang="pt-BR"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ 'Resultados dos Clientes' if resultados else 'Painel do Produtor' if modo == 'admin' else 'Acesso do Produtor' if modo == 'produtor' else 'Entrar' }} · Filareto Ads</title>
<style>{{ estilos|safe }}
.acesso {width:min(1280px,94%);margin:auto;padding:5vh 0}
.acesso.login {max-width:440px;min-height:100vh;min-height:100svh;display:grid;align-items:center}
.bloco {background:white;padding:24px;border-radius:18px;margin-bottom:18px}
.acesso h1,.acesso h2 {margin:8px 0 20px;color:#151b31;font-size:1.45rem}
.acesso h2 {font-size:1.1rem}
.acesso .brand {margin-bottom:20px}
.login .bloco {margin:0;padding:clamp(22px,6vw,38px);box-shadow:0 22px 64px #050b2540}
.login .brand {font-size:1.75rem;justify-content:center;margin-bottom:26px}
.login h1 {font-size:1.14rem;text-align:center;color:#424c68;font-weight:600}
.login .field {font-weight:600;font-size:.9rem}
.login .principal {min-height:48px}
.acesso a,.acesso button {font:inherit;font-weight:600;cursor:pointer;text-decoration:none;
border:0;border-radius:10px;padding:10px 14px;background:#eeefff;color:#3735a6}
.acesso .principal {background:#4745c7;color:white}
.acesso :is(button,a):hover {filter:brightness(.94)}
.acesso .linha {display:flex;flex-wrap:wrap;align-items:center;gap:10px}
.acesso .novo {align-items:end}
.acesso .abas {margin:12px 0 22px}
.acesso .filtro {display:flex;flex-wrap:wrap;align-items:center;gap:12px}
.filtro select {font:inherit;border:1px solid #cbd3e1;padding:10px;border-radius:10px;background:white}
.acesso .metricas {font-variant-numeric:tabular-nums}
.metricas td:nth-child(2) {font-size:1.05rem;font-weight:800;color:#3735a6;background:#f5f5ff}
.metricas td:last-child {color:#526078;white-space:normal;min-width:145px}
.filtro button:disabled {opacity:.65;cursor:wait}
.novo .field {flex:1 1 190px}
.acesso .aviso {padding:12px;background:#fff3d9;color:#724009;border-radius:10px;overflow-wrap:anywhere}
.acesso table {width:100%;text-align:left;border-collapse:collapse;font-size:.86rem}
.acesso td,.acesso th {padding:14px 8px;border-bottom:1px solid #dce3ee;white-space:nowrap}
.acesso th {color:#526078}
.acesso td button {padding:7px;font-size:.8rem}
.acesso .excluir,.Bloqueado {color:#a21b39;background:#ffebef}
.Ativo {color:#116049;background:#d9f9ef}
.Expirado {color:#875207;background:#fff3d9}
.acesso strong {padding:5px 9px;border-radius:20px}
.login form {display:grid;gap:18px}
.login footer {text-align:center;margin-top:22px;font-size:.85rem}
.login footer a {background:none;color:#526078}
</style></head><body>
<main class="acesso {{ 'login' if modo != 'admin' }}">
<div class="bloco">
{% include 'marca.html' %}
{% if modo == 'admin' %}
<div class="linha"><h1 style="margin-right:auto">Painel do Produtor</h1>
<a class="principal" href="/">Abrir Ferramenta de Anúncios</a><a href="/logout">Sair</a></div>
<nav class="linha abas" aria-label="Painel do produtor">
<a href="/admin"{% if not resultados %} class="principal" aria-current="page"{% endif %}>Acessos</a>
<a href="/admin?aba=resultados"{% if resultados %} class="principal" aria-current="page"{% endif %}>Resultados dos Clientes</a>
</nav>
{% for msg in get_flashed_messages() %}<p class="aviso">{{ msg }}</p>{% endfor %}
{% if resultados %}
<h2>Resultados dos Clientes · {{ clientes|length }}</h2>
<form class="filtro" id="filtro-resultados">
<label for="periodo">Período</label>
<select id="periodo">
<option value="today">Hoje</option>
<option value="last_7d" selected>Últimos 7 dias</option>
<option value="last_30d">Últimos 30 dias</option>
</select>
<button class="principal" type="submit">Atualizar Resultados</button>
<small role="status" id="progresso"></small>
</form>
<p>O CPC é o custo médio por clique na conta de anúncios. Os valores usam a moeda da conta.</p>
<div style="overflow:auto">
<table class="metricas">
<thead><tr><th>Cliente</th><th>CPC</th><th>Cliques</th><th>Valor gasto</th><th>Situação</th></tr></thead>
<tbody>
{% for c in clientes %}
<tr data-endpoint="{{ url_for('resultado_cliente', cliente_id=c.id) }}">
<td>{{ c.nome }} <small>#{{ c.id }}</small></td>
<td>—</td><td>—</td><td>—</td><td>Aguardando</td></tr>
{% else %}
<tr><td colspan="5">Nenhum cliente cadastrado.</td></tr>
{% endfor %}
</tbody></table></div>
</div>
<script>
const filtro = document.querySelector('#filtro-resultados');
const periodo = document.querySelector('#periodo');
const botao = filtro.querySelector('button');
const progresso = document.querySelector('#progresso');
const linhas = Array.from(document.querySelectorAll('tr[data-endpoint]'));
async function atualizar() {
  if (botao.disabled || !linhas.length) return;
  botao.disabled = periodo.disabled = true;
  const pendentes = linhas.slice();
  for (const linha of linhas) {
    for (const i of [1,2,3]) linha.cells[i].textContent = '—';
    linha.cells[4].textContent = 'Aguardando';
  }
  let prontas = 0;
  progresso.textContent = 'Consultando…';
  async function consultar() {
    while (pendentes.length) {
      const linha = pendentes.shift();
      const celulas = linha.cells;
      celulas[4].textContent = 'Consultando…';
      const controle = new AbortController();
      const limite = setTimeout(() => controle.abort(), 30000);
      try {
        const resposta = await fetch(linha.dataset.endpoint, {
          method: 'POST', signal: controle.signal,
          body: new URLSearchParams({periodo: periodo.value, csrf: {{ session.get('csrf', '')|tojson }}})
        });
        if (resposta.status === 403) {
          celulas[4].textContent = 'Sessão expirada. Entre novamente.';
          continue;
        }
        if (!resposta.ok) throw new Error();
        const dados = await resposta.json();
        if (dados.moeda) {
          const dinheiro = new Intl.NumberFormat('pt-BR', {style:'currency', currency:dados.moeda});
          celulas[1].textContent = dados.cpc === null ? '—' : dinheiro.format(dados.cpc);
          celulas[2].textContent = dados.cliques.toLocaleString('pt-BR');
          celulas[3].textContent = dinheiro.format(dados.gasto);
        }
        celulas[4].textContent = dados.aviso;
      } catch {
        celulas[4].textContent = 'Consulta indisponível. Tente novamente.';
      } finally {
        clearTimeout(limite);
        progresso.textContent = (++prontas) + ' de ' + linhas.length + ' consultas concluídas';
      }
    }
  }
  try {
    await Promise.all(Array.from({length: 3}, consultar));
  } finally {
    botao.disabled = periodo.disabled = false;
  }
}
filtro.addEventListener('submit', evento => { evento.preventDefault(); atualizar(); });
atualizar();
</script>
{% else %}
<h2>Gerar Novo Acesso</h2>
{% macro campo_conta(c=none) %}
<label class="field">ID da Conta de Anúncios (Meta)
<input name="meta_ad_account_id" value="{{ c.meta_ad_account_id or '' }}" placeholder="act_123456789 ou 123456789"
       autocomplete="off" spellcheck="false"></label>
<label class="field">Página do Facebook (ID)
<input name="meta_page_id" value="{{ c.meta_page_id or '' }}" inputmode="numeric" pattern="[0-9]+" placeholder="Ex.: 123456789"></label>
<label class="field">Instagram (@)
<input name="instagram_perfil" value="{{ c.instagram_perfil or '' }}" placeholder="@seuperfil" autocapitalize="none"></label>
<label class="field">WhatsApp
<input name="whatsapp" type="tel" value="{{ c.whatsapp or '' }}" placeholder="+55 11 99999-9999"></label>
{% endmacro %}
<form method="post" class="linha novo">
<input type="hidden" name="csrf" value="{{ session.csrf }}">
<label class="field">Nome do Cliente<input name="nome" required></label>
{{ campo_conta() }}
<label class="field">Validade em dias<input type="number" name="dias" min="0" value="30"></label>
<button class="principal" name="acao" value="gerar">Gerar acesso</button></form>
<small>Para acesso vitalício, use 0 ou deixe a validade em branco.</small>
</div>
<div class="bloco" style="overflow:auto"><h2>Clientes · {{ clientes|length }}</h2>
<table><thead><tr>{% for titulo in ['Nome','WhatsApp','Código','Status','Validade','Último acesso','Ações'] %}
<th>{{ titulo }}</th>{% endfor %}</tr></thead><tbody>
{% for c in clientes %}{% set status = status_cliente(c) %}
<tr><td>{{ c.nome }}
<details>
<summary style="cursor:pointer;color:#3735a6">{{ c.meta_ad_account_id or 'Vincular conta Meta' }} · Editar</summary>
<form method="post" style="gap:8px;margin-top:10px">
<input type="hidden" name="csrf" value="{{ session.csrf }}">
<input type="hidden" name="id" value="{{ c.id }}">
{{ campo_conta(c) }}
<button class="principal" name="acao" value="salvar_conta">Salvar dados</button>
</form></details></td><td>{{ c.whatsapp or '—' }}</td>
<td><code>{{ c.codigo }}</code> <button type="button" data-copy="{{ c.codigo }}">Copiar</button></td>
<td><strong class="{{ status }}">{{ status }}</strong></td>
<td>{{ c.expira_em|data_br if c.expira_em else 'Vitalício' }}</td>
<td>{{ c.ultimo_acesso|data_br if c.ultimo_acesso else 'Nunca' }}</td>
<td><form method="post">
<input type="hidden" name="csrf" value="{{ session.csrf }}"><input type="hidden" name="id" value="{{ c.id }}">
<button name="acao" value="alternar">{{ 'Bloquear' if c.ativo else 'Liberar' }}</button>
<button name="acao" value="renovar">+30 dias</button>
<button class="excluir" name="acao" value="excluir" onclick="return confirm('Excluir este acesso definitivamente?')">Excluir</button>
</form></td></tr>
{% else %}<tr><td colspan="7">Nenhum cliente cadastrado.</td></tr>{% endfor %}
</tbody></table>
<script>
document.querySelectorAll('[data-copy]').forEach(b => b.onclick = async () => {
  try {
    await navigator.clipboard.writeText(b.dataset.copy);
    b.textContent = 'Copiado!';
    setTimeout(() => b.textContent = 'Copiar', 1600);
  } catch { window.prompt('Copie o código', b.dataset.copy); }
});
</script>
{% endif %}
{% else %}
<h1>{{ 'Acesso do Produtor' if modo == 'produtor' else 'Acesso do cliente' }}</h1>
{% for msg in get_flashed_messages() %}<p class="aviso" role="alert">{{ msg }}</p>{% endfor %}
<form method="post">
{% if modo == 'produtor' %}
<label class="field">Usuário<input name="usuario" autocomplete="username" required autofocus></label>
<label class="field">Senha<input name="senha" type="password" autocomplete="current-password" required></label>
{% else %}
<label class="field">Código de Acesso<input name="codigo" placeholder="Digite seu código" spellcheck="false" required autofocus></label>
{% endif %}
<button class="principal">Entrar</button></form>
<footer>{% if modo == 'cliente' %}<a href="/admin/login">Acesso do Produtor</a>
{% else %}<a href="/login">Voltar ao login</a>{% endif %}</footer>
{% endif %}
</div></main></body></html>
"""


ESTILOS_SAAS = HTML_TEMPLATE.split("<style>", 1)[1].split("</style>", 1)[0]
BANCO = Path(__file__).with_name("saas_acessos.db")
ADMIN_USER = os.getenv("ADMIN_USER")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD")


DATABASE_URL = os.getenv("DATABASE_URL", "").strip()


def banco():
    return conectar(DATABASE_URL, BANCO)


def normalizar_codigo(valor):
    return "".join(valor.split()).upper()


def iniciar_banco():
    with banco() as db:
        criar_tabelas(db)
        if not DATABASE_URL and not db.execute("SELECT 1 FROM config WHERE chave='importado'").fetchone():
            origem = BANCO.with_name("clientes.json")
            for antigo in json.loads(origem.read_text(encoding="utf-8")) if origem.exists() else []:
                db.execute("""INSERT INTO clientes
                    (nome,codigo,ativo,expira_em,criado_em) VALUES (?,?,?,?,?) ON CONFLICT(codigo) DO NOTHING""",
                    (antigo["cliente"], normalizar_codigo(antigo["codigo"]), antigo.get("ativo", True),
                     antigo["vence_em"][:10], antigo["criado_em"]))
            db.execute("INSERT INTO config VALUES ('importado','1')")
        app.secret_key = os.getenv("FLASK_SECRET_KEY", "").strip()
        if not app.secret_key:
            db.execute("INSERT INTO config (chave,valor) VALUES ('secret',?) ON CONFLICT(chave) DO NOTHING", (secrets.token_hex(32),))
            app.secret_key = db.execute("SELECT valor FROM config WHERE chave='secret'").fetchone()["valor"]


iniciar_banco()


def status_cliente(cliente):
    if cliente["ativo"] != 1:
        return "Bloqueado"
    if cliente["expira_em"] and cliente["expira_em"] < datetime.now(regras.BRASILIA).date().isoformat():
        return "Expirado"
    return "Ativo"


def consultar_acesso(codigo, registrar=False):
    with banco() as db:
        cliente = db.execute("SELECT * FROM clientes WHERE codigo=?", (codigo,)).fetchone()
        if cliente is None:
            return None, "Código inválido."
        status = status_cliente(cliente)
        if status != "Ativo":
            return None, "Seu acesso está bloqueado." if status == "Bloqueado" else "Seu acesso expirou."
        if registrar:
            db.execute("UPDATE clientes SET ultimo_acesso=? WHERE id=?",
                       (datetime.now(regras.BRASILIA).replace(tzinfo=None).isoformat(" ", "seconds"), cliente["id"]))
        return cliente, None


def protegido(view):
    @wraps(view)
    def verificar(*args, **kwargs):
        if session.get("is_admin") is True:
            g.nome, g.codigo = "Modo Produtor", "PRODUTOR"
        else:
            codigo = session.get("cliente_codigo")
            g.cliente, erro = consultar_acesso(codigo) if codigo else (None, "Entre com seu código de acesso.")
            if erro:
                session.clear()
                flash(erro)
                if request.path.startswith("/api/"):
                    return jsonify(ok=False, erro=erro), 401
                return redirect(url_for("login"))
            g.nome, g.codigo = g.cliente["nome"], codigo
        return view(*args, **kwargs)
    return verificar


@app.after_request
def evitar_cache(resposta):
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


@app.template_filter("data_br")
def data_br(valor):
    data = datetime.fromisoformat(valor)
    if len(valor) == 10:
        return data.strftime("%d/%m/%Y")
    return regras.horario(data if data.tzinfo else data.replace(tzinfo=regras.BRASILIA))


def tela(modo, **dados):
    return render_template_string(ACESSOS_HTML, modo=modo, estilos=ESTILOS_SAAS, **dados)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        session.clear()
        codigo = normalizar_codigo(request.form.get("codigo", ""))
        cliente, erro = consultar_acesso(codigo, registrar=True)
        if cliente:
            session["cliente_codigo"] = codigo
            return redirect(url_for("index"))
        flash(erro)
    return tela("cliente")


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        session.clear()
        if (ADMIN_USER and ADMIN_USER.strip() and ADMIN_PASSWORD and ADMIN_PASSWORD.strip()
                and compare_digest(request.form.get("usuario", "").encode(), ADMIN_USER.encode())
                and compare_digest(request.form.get("senha", "").encode(), ADMIN_PASSWORD.encode())):
            session["is_admin"] = True
            session["csrf"] = secrets.token_urlsafe(32)
            return redirect(url_for("admin"))
        flash("Usuário ou senha incorretos.")
    return tela("produtor")


@app.route("/logout", methods=["GET", "POST"])
@app.post("/criador/sair")
def logout():
    session.clear()
    return redirect(url_for("login"))


def alterar_acesso(db):
    acao = request.form.get("acao")
    hoje = datetime.now(regras.BRASILIA).date()
    if acao in ("gerar", "salvar_conta"):
        pagina = request.form.get("meta_page_id", "").strip()
        perfil = request.form.get("instagram_perfil", "").strip()
        whatsapp = request.form.get("whatsapp", "").strip()
        if pagina and not re.fullmatch("[0-9]+", pagina):
            return "Informe somente os números do ID da Página do Facebook."
        if perfil:
            usuario = perfil.removeprefix("@")
            if not re.fullmatch("[A-Za-z0-9_.]{1,30}", usuario) or usuario in (".", ".."):
                return "Informe o nome do perfil do Instagram, por exemplo @seuperfil."
            perfil = "@" + usuario
        if whatsapp and not re.fullmatch("[1-9][0-9]{7,14}", re.sub(r"[\s()+.-]", "", whatsapp)):
            return "Confira o número do WhatsApp e inclua o DDD."
        conta = normalizar_account_id(request.form.get("meta_ad_account_id", "").lower())
        if conta and not re.fullmatch(r"act_[0-9]+", conta):
            return "ID da conta inválido. Use apenas números ou act_ seguido de números."
        if acao == "salvar_conta":
            cliente_id = request.form.get("id", type=int)
            if not cliente_id or cliente_id < 1:
                abort(400)
            atualizado = db.execute("""UPDATE clientes SET meta_ad_account_id=?, meta_page_id=?,
                instagram_perfil=?, whatsapp=? WHERE id=?""",
                (conta or None, pagina or None, perfil or None, whatsapp or None, cliente_id))
            if not atualizado.rowcount:
                return "Cliente não encontrado."
            return "Dados do cliente atualizados."
    if acao == "gerar":
        nome = request.form.get("nome", "").strip()
        dias = request.form.get("dias", "30").strip() or "0"
        if not nome:
            return "Informe o nome do cliente."
        if not dias.isdecimal() or len(dias) > 7 or int(dias) > (date.max - hoje).days:
            return "Informe uma validade em dias válida, a partir de zero."
        fim = (hoje + timedelta(days=int(dias))).isoformat() if int(dias) else None
        while True:
            letras = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
            codigo = f"ADS-{letras[:4]}-{letras[4:]}"
            inserido = db.execute("""INSERT INTO clientes
                (nome,whatsapp,codigo,expira_em,criado_em,meta_ad_account_id,meta_page_id,instagram_perfil)
                VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(codigo) DO NOTHING""",
                (nome, whatsapp or None, codigo, fim, datetime.now(regras.BRASILIA).replace(tzinfo=None).isoformat(" ", "seconds"),
                 conta or None, pagina or None, perfil or None))
            if inserido.rowcount:
                return f"Acesso gerado para {nome} · {codigo}"
    chave = (request.form.get("id"),)
    if acao == "alternar":
        db.execute("UPDATE clientes SET ativo=1-ativo WHERE id=?", chave)
    elif acao == "renovar":
        if DATABASE_URL:
            sql = """UPDATE clientes SET ativo=1,
                expira_em=to_char(GREATEST(NULLIF(expira_em,'')::date, ?::date) + 30, 'YYYY-MM-DD')
                WHERE id=? AND GREATEST(coalesce(expira_em,''), ?) <= '9999-12-01'"""
        else:
            sql = """UPDATE clientes SET ativo=1,
                expira_em=date(max(coalesce(expira_em,''), ?), '+30 days') WHERE id=?
                AND max(coalesce(expira_em,''), ?) <= '9999-12-01'"""
        if not db.execute(sql, (hoje.isoformat(), *chave, hoje.isoformat())).rowcount:
            return "Não foi possível estender a validade."
    elif acao == "excluir":
        db.execute("DELETE FROM clientes WHERE id=?", chave)
    else:
        abort(400)
    return "Cadastro atualizado."


@app.get("/criador")
def criador():
    return redirect(url_for("admin"))


@app.route("/admin", methods=["GET", "POST"])
def admin():
    if session.get("is_admin") is not True:
        return redirect(url_for("admin_login"))
    if request.method == "POST":
        if not session.get("csrf") or not compare_digest(session["csrf"].encode(), request.form.get("csrf", "").encode()):
            abort(400, "Sessão expirada. Reabra o painel.")
        with banco() as db:
            flash(alterar_acesso(db))
        return redirect(url_for("admin"))
    if request.args.get("aba") == "resultados":
        with banco() as db:
            clientes = db.execute("SELECT id, nome FROM clientes ORDER BY nome, id").fetchall()
        return tela("admin", clientes=clientes, resultados=True)
    with banco() as db:
        clientes = db.execute("SELECT * FROM clientes ORDER BY id DESC").fetchall()
    return tela("admin", clientes=clientes, status_cliente=status_cliente)


def consultar_metricas_meta(conta, token, periodo):
    try:
        resposta = requests.get(
            f"https://graph.facebook.com/{API_VERSION}/{conta}/insights",
            headers={"Authorization": f"Bearer {token}"},
            params={"fields": "account_currency,cpc,clicks,spend", "level": "account",
                    "date_preset": periodo},
            timeout=(3, 8), allow_redirects=False,
        )
        corpo = resposta.json()
        if not resposta.ok or "error" in corpo:
            codigo = corpo.get("error", {}).get("code")
            if codigo == 190:
                return {"aviso": "Token inválido ou expirado"}
            if codigo in (10, 200) or resposta.status_code == 403:
                return {"aviso": "Sem permissão para consultar a conta"}
            return {"aviso": "Não foi possível consultar a Meta"}
        if not corpo["data"]:
            return {"aviso": "Sem dados no período"}
        linha = corpo["data"][0]
        moeda = linha["account_currency"]
        cliques = int(linha.get("clicks", 0))
        gasto = Decimal(linha["spend"])
        if not re.fullmatch("[A-Z]{3}", moeda) or not gasto.is_finite() or cliques < 0:
            raise ValueError
        if not cliques and not gasto:
            return {"aviso": "Sem dados no período"}
        cpc = None
        if cliques:
            cpc = Decimal(linha["cpc"]) if linha.get("cpc") else gasto / cliques
            if not cpc.is_finite():
                raise ValueError
        return {"moeda": moeda, "cpc": str(cpc) if cpc is not None else None,
                "gasto": str(gasto), "cliques": cliques,
                "aviso": "Com dados" if cliques else "Sem cliques no período"}
    except requests.Timeout:
        return {"aviso": "Tempo de consulta esgotado"}
    except (requests.RequestException, ValueError, InvalidOperation, KeyError, TypeError, AttributeError):
        return {"aviso": "Consulta indisponível. Tente novamente."}


@app.post("/admin/resultados/<int:cliente_id>")
def resultado_cliente(cliente_id):
    if (session.get("is_admin") is not True or not session.get("csrf")
            or not compare_digest(session["csrf"].encode(), request.form.get("csrf", "").encode())):
        abort(403)
    periodo = request.form.get("periodo")
    if periodo not in ("today", "last_7d", "last_30d"):
        abort(400)
    with banco() as db:
        cliente = db.execute("SELECT meta_ad_account_id FROM clientes WHERE id=?", (cliente_id,)).fetchone()
    if not cliente:
        abort(404)
    token = os.getenv(f"META_ACCESS_TOKEN_{cliente_id}", "").strip() or DEFAULT_TOKEN.strip()
    # A conta global de criação não identifica o titular das métricas.
    conta = (cliente["meta_ad_account_id"] or "").strip() or os.getenv(f"META_AD_ACCOUNT_ID_{cliente_id}", "")
    conta = normalizar_account_id(conta.lower())
    if not token or not re.fullmatch(r"act_[0-9]+", conta):
        return jsonify(aviso="Sem conexão")
    return jsonify(consultar_metricas_meta(conta, token, periodo))


@app.get("/meus-anuncios")
@protegido
def meus_anuncios():
    if not g.get("cliente"):
        return redirect(url_for("admin"))
    session.setdefault("csrf_anuncios", secrets.token_urlsafe(32))
    return render_template("meus_anuncios.html", estilos=ESTILOS_SAAS,
                           url_recarga=link_pagamento(conta_publicacao()[0]))


@app.route("/api/meus-anuncios", methods=["GET", "POST"])
@protegido
def api_meus_anuncios():
    cliente = g.get("cliente")
    if not cliente:
        return jsonify(erro="Entre com seu acesso de cliente."), 403
    if request.method == "POST":
        csrf = session.get("csrf_anuncios")
        if not csrf or not compare_digest(csrf.encode(), request.headers.get("X-CSRF-Token", "").encode()):
            return jsonify(erro="Reabra Meus Anúncios para confirmar sua sessão."), 403
    chave = cliente["id"]
    conta = (cliente["meta_ad_account_id"] or "").strip() or os.getenv(f"META_AD_ACCOUNT_ID_{chave}", "")
    conta = normalizar_account_id(conta.lower())
    token = os.getenv(f"META_ACCESS_TOKEN_{chave}", "").strip() or DEFAULT_TOKEN.strip()
    if not re.fullmatch(r"act_[0-9]+", conta):
        return jsonify(erro="Sua conta de anúncios ainda não foi conectada."), 409
    if not token:
        return jsonify(erro="A conexão com a Meta precisa ser configurada pelo produtor."), 409
    try:
        if request.method == "GET":
            periodo = request.args.get("periodo", "last_7d")
            cursor = request.args.get("cursor", "")
            if periodo not in ("today", "last_7d", "last_30d") or len(cursor) > 4096:
                return jsonify(erro="Período ou página inválida."), 400
            return jsonify(consultar_anuncios(conta, token, periodo, cursor, banco=banco))
        anuncio = request.form.get("id", "")
        status = request.form.get("status", "")
        if not re.fullmatch(r"[0-9]{1,30}", anuncio) or status not in ("ACTIVE", "PAUSED"):
            return jsonify(erro="Anúncio ou status inválido."), 400
        return jsonify(mudar_status(conta, token, anuncio, status, banco=banco,
                                     confirmacao=request.form.get("confirmacao", ""),
                                     conjunto=request.form.get("alvo") == "conjunto"))
    except ConfirmarAtivacao as erro:
        return jsonify(erro=str(erro), confirmar=erro.chave), 409
    except FalhaAnuncio as erro:
        return jsonify(erro=str(erro), detalhes=ocultar_credenciais(erro.detalhes, token)), erro.codigo


def listar_recursos_meta(recurso, token):
    url = f"https://graph.facebook.com/{API_VERSION}/{recurso}"
    params = {"fields": "id,name", "access_token": token}
    paginas = {}
    cursores = set()
    try:
        while True:
            resposta = requests.get(url, params=params, timeout=15)
            dados = resposta.json()
            if not resposta.ok or not isinstance(dados, dict) or "error" in dados:
                erro = dados.get("error") if isinstance(dados, dict) else None
                if isinstance(erro, dict):
                    detalhes = ocultar_credenciais(detalhes_graph(erro, resposta.status_code), token)
                    g.falha_recurso = dict(
                        erro=traduzir_erro_meta(detalhes, erro.get("code"), erro.get("error_subcode"), resposta.status_code),
                        detalhes=detalhes,
                    )
                return None
            itens = dados.get("data")
            if not isinstance(itens, list):
                return None
            for item in itens:
                pagina_id = item.get("id") if isinstance(item, dict) else None
                if pagina_id:
                    pagina_id = str(pagina_id)
                    paginas.setdefault(pagina_id, {
                        "id": pagina_id,
                        "name": str(item.get("name") or pagina_id),
                    })
            paginacao = dados.get("paging") or {}
            if not paginacao.get("next"):
                return list(paginas.values())
            cursor = (paginacao.get("cursors") or {}).get("after")
            if not cursor or cursor in cursores:
                return None
            cursores.add(cursor)
            params["after"] = cursor
    except (requests.RequestException, ValueError):
        return None


def consultar_paginas(account_id, token):
    conta = account_id.strip()
    if not conta.startswith("act_"):
        conta = f"act_{conta}"
    vinculadas = listar_recursos_meta(f"{conta}/promote_pages", token)
    if vinculadas or g.get("cliente"):
        return vinculadas
    alternativas = listar_recursos_meta("me/accounts", token)
    return alternativas if alternativas is not None else vinculadas


def conta_publicacao():
    if session.get("is_admin") is True:
        return normalizar_account_id(DEFAULT_ACCOUNT_ID), DEFAULT_TOKEN.strip()
    chave = g.cliente["id"]
    conta = (g.cliente["meta_ad_account_id"] or "").strip() or os.getenv(f"META_AD_ACCOUNT_ID_{chave}", "")
    token = os.getenv(f"META_ACCESS_TOKEN_{chave}", "").strip() or DEFAULT_TOKEN.strip()
    conta = normalizar_account_id(conta.lower())
    return (conta, token) if re.fullmatch(r"act_[0-9]+", conta) else ("", "")


@app.context_processor
def recarga_cliente():
    if request.endpoint == "index" and g.get("cliente"):
        return {"url_recarga": link_pagamento(conta_publicacao()[0])}
    return {}


cache_pagamento = CachePagamento()


def consultar_pagamento_meta(conta, token):
    conta = normalizar_account_id(conta.lower())
    if not re.fullmatch(r"act_[0-9]+", conta) or not token:
        return {"estado": "neutro"}
    try:
        dados = consultar_objeto_meta(
            requests.get, conta, token, "Pagamento", params={"fields": CAMPOS_PAGAMENTO},
            timeout=(3, 5), registrar=False,
        )
    except ErroMeta as erro:
        orientacao = traduzir_erro_meta(ocultar_credenciais(str(erro), token), erro.codigo,
                                        erro.subcodigo, erro.http_status)
        app.logger.info("Consulta de pagamento indisponível. %s", orientacao)
        return {"estado": "neutro"}
    perfil = classificar_pagamento(dados)
    if perfil["estado"] == "neutro" and "funding_source_details" not in dados:
        app.logger.info("Detalhes de pagamento ausentes. Confira a permissão MANAGE.")
    return ocultar_credenciais(perfil, token)


@app.get("/api/pagamento")
@protegido
def api_pagamento():
    if not g.get("cliente"):
        return jsonify(estado="neutro"), 403
    conta, token = conta_publicacao()
    if not conta or not token:
        return jsonify(estado="neutro")
    perfil = cache_pagamento.consultar(
        g.cliente["id"], conta, token, request.args.get("atualizar") == "1",
        lambda: consultar_pagamento_meta(conta, token),
    )
    return jsonify(perfil)


@app.post("/api/paginas")
@protegido
def api_paginas():
    pagina = pagina_configurada()
    if pagina and g.get("cliente"):
        return jsonify(ok=True, pages=[], default_page_id=pagina)
    resultado = {"ok": False, "pages": [], "default_page_id": pagina}
    account_id, token = conta_publicacao()
    if not account_id or not token:
        return jsonify(resultado), 422

    paginas = consultar_paginas(account_id, token)
    if paginas is None:
        resultado["erro"] = "Não foi possível consultar as Páginas na Meta."
        resultado.update(g.get("falha_recurso", {}))
        return jsonify(resultado), 502

    resultado.update(ok=True, pages=paginas)
    return jsonify(resultado)


@app.post("/api/pixels")
@protegido
def api_pixels():
    conta, token = conta_publicacao()
    if not conta or not token:
        return jsonify(ok=False, pixels=[], erro="Conta Meta não configurada."), 422

    pixels = listar_recursos_meta(f"{conta}/adspixels", token)
    if pixels is None:
        return jsonify(ok=False, pixels=[], **g.get("falha_recurso", {"erro": "Não foi possível consultar os Pixels na Meta."})), 502
    return jsonify(ok=True, pixels=pixels, erro="")


class ErroMeta(Exception):
    def __init__(self, mensagem, *, codigo=None, subcodigo=None, http_status=None):
        super().__init__(mensagem)
        self.codigo = str(codigo) if codigo is not None else None
        self.subcodigo = str(subcodigo)
        self.http_status = http_status


class UploadMultipart:
    """Envia o arquivo em blocos com Content-Length, sem copiá-lo inteiro para a memória."""

    def __init__(self, arquivo, campo, extensao):
        boundary = uuid4().hex
        formato = (FORMATOS_IMAGEM | FORMATOS_VIDEO)[extensao]
        self.content_type = f"multipart/form-data; boundary={boundary}"
        self.cabecalho = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{campo}"; filename="criativo{extensao}"\r\n'
            f"Content-Type: {formato}\r\n\r\n"
        ).encode("ascii")
        self.rodape = f"\r\n--{boundary}--\r\n".encode("ascii")
        self.metadados = {"campo": campo, "arquivo": f"criativo{extensao}", "mime": formato}
        self.stream = arquivo.stream
        self.tamanho = self.stream.seek(0, os.SEEK_END)
        self.stream.seek(0)

    def __len__(self):
        return len(self.cabecalho) + self.tamanho + len(self.rodape)

    def __iter__(self):
        yield self.cabecalho
        yield from iter(lambda: self.stream.read(64 * 1024), b"")
        yield self.rodape


def validar_criativo(arquivo, capa, form):
    if not arquivo:
        raise ValueError("Selecione um vídeo para criar o anúncio. Nenhum objeto foi enviado à Meta.")
    extensao = PurePath(arquivo.filename).suffix.lower()
    if extensao not in FORMATOS_VIDEO:
        raise ValueError("Selecione um vídeo MP4 ou MOV.")
    if capa and (extensao not in FORMATOS_VIDEO or PurePath(capa.filename).suffix.lower() not in FORMATOS_IMAGEM):
        raise ValueError("A capa deve ser uma imagem JPG, JPEG, PNG ou WEBP e acompanhar um vídeo.")
    if not form["titulo_anuncio"] or not form["texto_principal"]:
        raise ValueError("Preencha o título e o texto principal do anúncio.")
    for midia in (arquivo, capa):
        if midia:
            amostra = midia.stream.read(1)
            midia.stream.seek(0)
            if not amostra:
                raise ValueError("O arquivo de mídia ou capa está vazio.")
    return extensao


def validar_lote(arquivos, campos, form):
    videos = arquivos.getlist("criativo_arquivo")
    titulos, textos = campos.getlist("titulo_anuncio"), campos.getlist("texto_principal")
    if not 1 <= len(videos) <= 4 or not len(videos) == len(titulos) == len(textos):
        raise ValueError("Envie de 1 a 4 vídeos, cada um com título e texto principal.")
    if set(arquivos) - {"criativo_arquivo", "capa_video"} or len(arquivos.getlist("capa_video")) > 1:
        raise ValueError("Envie apenas os vídeos e a capa opcional do primeiro.")
    lote = []
    total = 0
    for i, arquivo in enumerate(videos):
        capa = arquivos.get("capa_video") if i == 0 else None
        dados = dict(form, titulo_anuncio=titulos[i].strip(), texto_principal=textos[i].strip())
        extensao = validar_criativo(arquivo, capa, dados)
        for midia in (arquivo, capa):
            if midia:
                total += midia.stream.seek(0, os.SEEK_END)
                midia.stream.seek(0)
        if total >= app.config["MAX_CONTENT_LENGTH"]:
            raise ValueError("O lote e a capa devem somar menos de 100 MB.")
        lote.append((arquivo, capa, extensao, dados))
    return lote


def publicar_video(conta, token, pagina, item, destino, grupo, status, linha):
    arquivo, capa, extensao, dados = item
    linha["etapa"] = "Upload"
    spec = montar_criativo(conta, token, pagina, arquivo, capa, extensao, dados, destino, linha)
    linha["etapa"] = "Criativo"
    linha["criativo"] = criar_objeto_meta(conta, "adcreatives", token, "Criativo", {
        "name": linha["titulo"], "object_story_spec": spec,
    })
    linha["etapa"] = "Anúncio"
    linha["anuncio"] = criar_objeto_meta(conta, "ads", token, "Anúncio", {
        "name": linha["titulo"], "adset_id": grupo,
        "creative": {"creative_id": linha["criativo"]}, "status": status,
    })
    linha["estado"] = "Criado pausado" if status == "PAUSED" else "Enviado para análise"


def ocultar_credenciais(valor, token):
    if isinstance(valor, dict):
        return {
            ocultar_credenciais(chave, token): (
                "[oculto]" if chave.lower() in {"access_token", "authorization"} else ocultar_credenciais(item, token)
            )
            for chave, item in valor.items()
        }
    if isinstance(valor, (list, tuple)):
        return [ocultar_credenciais(item, token) for item in valor]
    if isinstance(valor, str):
        for segredo in {token, DEFAULT_TOKEN} - {""}:
            for variacao in {segredo, quote(segredo, safe=""), quote_plus(segredo)}:
                valor = valor.replace(variacao, "[oculto]")
        return re.sub(
            r"(?i)((?:access_token|authorization)[\x22\x27]?\s*[=:]\s*[\x22\x27]?(?:Bearer\s+)?)[^&\s\x22\x27,;<>}]+",
            r"\1[oculto]", valor,
        )
    return valor


def registrar_meta(etapa, recurso, payload, status, resposta, token):
    registro = {
        "horario": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "execucao": g.get("execucao_meta"),
        "etapa": etapa,
        "recurso": recurso,
        "payload": payload,
        "http_status": status,
        "resposta": resposta,
    }
    META_LOG.info(json.dumps(ocultar_credenciais(registro, token), ensure_ascii=False))


def consultar_objeto_meta(metodo, recurso, token, etapa, *, timeout=15, registrar=True, **kwargs):
    url = f"https://graph.facebook.com/{API_VERSION}/{recurso}"
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"Bearer {token}"
    payload = kwargs.get("data", kwargs.get("params"))
    if isinstance(payload, UploadMultipart):
        payload = {**payload.metadados, "bytes": payload.tamanho}

    try:
        resposta = metodo(url, headers=headers, timeout=timeout, allow_redirects=False, **kwargs)
    except requests.RequestException as erro:
        if registrar:
            registrar_meta(etapa, recurso, payload, None, {"falha": str(erro)}, token)
        raise ErroMeta(f"{etapa}: falha na conexão com a Meta.") from None

    try:
        dados = resposta.json()
    except ValueError:
        if registrar:
            registrar_meta(etapa, recurso, payload, resposta.status_code, {"corpo": resposta.text}, token)
        raise ErroMeta(f"{etapa}: a Meta retornou uma resposta inválida (HTTP {resposta.status_code}).",
                       http_status=resposta.status_code) from None

    if registrar:
        registrar_meta(etapa, recurso, payload, resposta.status_code, dados, token)
    if not isinstance(dados, dict):
        raise ErroMeta(f"{etapa}: a Meta retornou uma resposta inválida.", http_status=resposta.status_code)
    erro = dados.get("error")
    if isinstance(erro, dict):
        detalhes = ocultar_credenciais(detalhes_graph(erro, resposta.status_code), token)
        raise ErroMeta(
            f"{etapa}: erro da Meta.\n{detalhes}",
            codigo=erro.get("code"), subcodigo=erro.get("error_subcode"), http_status=resposta.status_code,
        )
    if not 200 <= resposta.status_code < 300:
        raise ErroMeta(f"{etapa}: a Meta retornou HTTP {resposta.status_code}.", http_status=resposta.status_code)
    return dados


def criar_objeto_meta(conta, recurso, token, etapa, dados):
    payload = {
        chave: json.dumps(valor, ensure_ascii=False) if isinstance(valor, (dict, list)) else valor
        for chave, valor in dados.items()
    }
    resultado = consultar_objeto_meta(requests.post, f"{conta}/{recurso}", token, etapa, data=payload)
    if not resultado.get("id"):
        raise ErroMeta(f"{etapa}: a Meta não retornou o ID.")
    return str(resultado["id"])


def subir_arquivo_meta(conta, recurso, campo, token, etapa, arquivo, extensao):
    upload = UploadMultipart(arquivo, campo, extensao)
    if not upload.tamanho:
        raise ErroMeta(f"{etapa}: o arquivo está vazio.")
    return consultar_objeto_meta(
        requests.post, f"{conta}/{recurso}", token, etapa,
        timeout=(30, 300) if recurso == "advideos" else (10, 180),
        data=upload, headers={"Content-Type": upload.content_type},
    )


def subir_imagem(conta, token, arquivo, etapa):
    resultado = subir_arquivo_meta(
        conta, "adimages", "filename", token, etapa, arquivo, PurePath(arquivo.filename).suffix.lower(),
    )
    imagens = resultado.get("images")
    if isinstance(imagens, dict):
        for imagem in imagens.values():
            if isinstance(imagem, dict) and imagem.get("hash"):
                return imagem["hash"]
    raise ErroMeta(f"{etapa}: a Meta não retornou o hash da imagem.")


def buscar_miniatura_video(video_id, token):
    etapa = f"Miniatura automática do vídeo (video_id: {video_id})"
    limite = time.monotonic() + 180
    while (restante := limite - time.monotonic()) > 0:
        resultado = consultar_objeto_meta(
            requests.get, f"{video_id}/thumbnails", token, etapa,
            timeout=min(60, restante), params={"fields": "uri,is_preferred"},
        )
        miniaturas = [
            item for item in (resultado.get("data") or [])
            if isinstance(item, dict) and item.get("uri")
        ]
        if miniaturas:
            preferida = next((item for item in miniaturas if item.get("is_preferred") is True), miniaturas[0])
            return preferida["uri"]
        time.sleep(max(0, min(3, limite - time.monotonic())))
    raise ErroMeta(
        f"{etapa}: o vídeo foi enviado, mas a Meta ainda não disponibilizou a miniatura. "
        "Envie uma imagem de capa ou tente novamente em instantes."
    )


def montar_criativo(conta, token, page_id, arquivo, capa, extensao, form, destino, etapa_upload):
    link, cta, instagram_id = destino
    texto = form["texto_principal"]
    titulo = form["titulo_anuncio"]
    spec = {"page_id": page_id}
    if instagram_id:
        spec["instagram_actor_id"] = instagram_id
    if extensao in FORMATOS_IMAGEM:
        image_hash = subir_imagem(conta, token, arquivo, "Upload da imagem")
        etapa_upload["id"] = image_hash
        spec["link_data"] = {
            "link": link,
            "name": titulo,
            "message": texto,
            "call_to_action": cta,
            "image_hash": image_hash,
        }
        return spec

    resultado = subir_arquivo_meta(conta, "advideos", "source", token, "Upload do vídeo", arquivo, extensao)
    video_id = resultado.get("id")
    if not video_id:
        raise ErroMeta("Upload do vídeo: a Meta não retornou o video_id.")
    video_id = str(video_id)
    etapa_upload["id"] = video_id
    dados_video = {"video_id": video_id, "title": titulo, "message": texto, "call_to_action": cta}
    if capa:
        dados_video["image_hash"] = subir_imagem(conta, token, capa, f"Upload da capa (video_id: {video_id})")
    else:
        dados_video["image_url"] = buscar_miniatura_video(video_id, token)
    spec["video_data"] = dados_video
    return spec


def validar_objetivo(form):
    objetivo = form["objetivo"]
    if objetivo not in OBJETIVOS:
        raise ValueError("Selecione um objetivo da campanha.")
    if objetivo == "whatsapp":
        if form["whatsapp_modo"] not in ("api_oficial", "link_direto"):
            raise ValueError("Selecione um modo válido do WhatsApp.")
        numero = re.sub(r"[\s()+.-]", "", form["whatsapp_numero"])
        if form["whatsapp_modo"] == "link_direto":
            brasileiro = re.fullmatch(r"(?:55)?([1-9][1-9][0-9]{8,9})", numero)
            if not brasileiro:
                raise ValueError("Informe o número brasileiro do WhatsApp com DDD.")
            numero = "55" + brasileiro.group(1)
        elif form["whatsapp_numero"] and not re.fullmatch(r"[1-9][0-9]{7,14}", numero):
            raise ValueError("Informe um número de WhatsApp válido com DDI e DDD.")
        form["whatsapp_numero"] = numero
    elif objetivo == "visita_perfil":
        usuario = re.sub(r"\s+", "", form["instagram_usuario"]).lstrip("@")
        if not re.fullmatch(r"[A-Za-z0-9_.]{1,30}", usuario) or usuario in (".", ".."):
            raise ValueError("Informe um nome de usuário válido do Instagram.")
        form["instagram_usuario"] = usuario
    elif objetivo == "venda_digital":
        try:
            link = urlsplit(form["link_destino"])
            if link.scheme not in ("http", "https") or not link.hostname or re.search(r"\s", form["link_destino"]):
                raise ValueError
        except ValueError:
            raise ValueError("Informe um link válido da página de vendas ou do checkout.") from None
        if form["cta"] not in OPCOES_CTA:
            raise ValueError("Escolha uma chamada para ação válida.")
        if not form["sem_pixel"]:
            if not re.fullmatch(r"[0-9]+", form["pixel_id"]):
                raise ValueError("Informe o ID do Pixel da Meta ou marque a opção sem Pixel.")
            if form["evento_conversao"] not in EVENTOS:
                raise ValueError("Escolha um evento de conversão válido.")


def configurar_objetivo(form, page_id, token, *, avisos):
    objetivo = form["objetivo"]
    conjunto = {"destination_type": "WEBSITE", "optimization_goal": "LINK_CLICKS"}
    if objetivo == "whatsapp":
        if form["whatsapp_modo"] == "link_direto":
            link = f"https://wa.me/{form['whatsapp_numero']}"
            cta = {"type": "CONTACT_US", "value": {"link": link}}
            return "OUTCOME_TRAFFIC", conjunto, (link, cta, "")
        try:
            pagina = consultar_objeto_meta(
                requests.get, page_id, token, "Validação do WhatsApp da Página",
                params={"fields": "id,name,whatsapp_number"}, registrar=False,
            )
        except ErroMeta as erro:
            if (erro.codigo in {"102", "190", "368", "5258005"} or erro.http_status == 401
                    or erro.subcodigo in {"368", "5258005"}):
                raise
            if erro.codigo in {"100", "10", "200", "294"} or erro.http_status == 403:
                app.logger.info("Pré-checagem de leitura do WhatsApp indisponível. Criação mantida.")
            else:
                raise
        else:
            if not str(pagina.get("whatsapp_number") or "").strip():
                raise ErroMeta(
                    "A Página não retornou WhatsApp Business vinculado. Vincule o número nas "
                    "Configurações da Página ou use o modo Link direto wa.me."
                )
        promovido = {"page_id": page_id}
        if form["whatsapp_numero"]:
            promovido["whatsapp_phone_number"] = form["whatsapp_numero"]
        conjunto.update(destination_type="WHATSAPP", optimization_goal="CONVERSATIONS",
                        promoted_object=promovido)
        cta = {"type": "WHATSAPP_MESSAGE", "value": {"app_destination": "WHATSAPP"}}
        return "OUTCOME_ENGAGEMENT", conjunto, ("https://api.whatsapp.com/send", cta, "")

    instagram_id = ""
    objetivo_meta = "OUTCOME_TRAFFIC"
    tipo_cta = "LEARN_MORE"
    if objetivo == "visita_perfil":
        link = f"https://www.instagram.com/{form['instagram_usuario']}/"
        try:
            pagina = consultar_objeto_meta(
                requests.get, page_id, token, "Consulta do Instagram Business",
                params={"fields": "instagram_business_account"},
            )
            instagram_id = (pagina.get("instagram_business_account") or {}).get("id", "")
            if not instagram_id:
                avisos.append("A Página não tem Instagram Business vinculado. O conjunto direciona cliques para o link do perfil.")
        except ErroMeta as erro:
            avisos.append(f"{erro} O conjunto direciona cliques para o link do perfil.")
        if instagram_id:
            conjunto.update(destination_type="INSTAGRAM_PROFILE", optimization_goal="VISIT_INSTAGRAM_PROFILE",
                            promoted_object={"instagram_actor_id": instagram_id})
    else:
        link = form["link_destino"]
        tipo_cta = form["cta"]
        if not form["sem_pixel"]:
            objetivo_meta = "OUTCOME_SALES"
            evento = form["evento_conversao"]
            if evento == "INITIATE_CHECKOUT":
                evento = "INITIATED_CHECKOUT"
            conjunto.update(optimization_goal="OFFSITE_CONVERSIONS", promoted_object={
                "pixel_id": form["pixel_id"], "custom_event_type": evento,
            })
        else:
            avisos.append("Modo sem Pixel: a campanha usa Tráfego e o conjunto otimiza cliques no link.")

    cta = {"type": tipo_cta, "value": {"link": link}}
    return objetivo_meta, conjunto, (link, cta, instagram_id)


def paginas_meta(recurso, token, campos, etapa):
    """Só termina sem resultados se a Meta confirmou a última página."""
    params = {"fields": campos, "limit": 100}
    vistos = set()
    while True:
        resposta = consultar_objeto_meta(requests.get, recurso, token, etapa, params=dict(params))
        itens = resposta.get("data")
        if not isinstance(itens, list) or not all(isinstance(i, dict) for i in itens):
            raise ErroMeta(f"{etapa}: resposta incompleta. Tente novamente.")
        yield from itens
        pagina = resposta.get("paging") or {}
        if not pagina.get("next"):
            return
        cursor = (pagina.get("cursors") or {}).get("after")
        if not cursor or cursor in vistos:
            raise ErroMeta(f"{etapa}: não foi possível confirmar todas as páginas.")
        vistos.add(cursor)
        params["after"] = cursor


def assinatura_cliente():
    return assinador_local(app.secret_key, g.cliente["id"] if g.get("cliente") else "admin",
                           conta_publicacao()[0])


@app.get("/api/localizacoes")
@protegido
def api_localizacoes():
    if not g.get("cliente"):
        return jsonify(erro="Entre com seu acesso de cliente."), 403
    termo = " ".join(request.args.get("q", "").split())
    if not 2 <= len(termo) <= 100:
        return jsonify(erro="Digite de 2 a 100 caracteres."), 400
    conta, token = conta_publicacao()
    if not conta or not token:
        return jsonify(erro="Peça ao suporte para conectar a conta de anúncios."), 409
    try:
        resposta = consultar_objeto_meta(requests.get, "search", token, "Localização", params={
            "type": "adgeolocation", "q": termo, "country_code": "BR",
            "location_types": json.dumps(["city", "region"]), "limit": 50,
        })
    except ErroMeta as erro:
        detalhes = ocultar_credenciais(str(erro), token)
        return jsonify(erro=traduzir_erro_meta(detalhes, erro.codigo, erro.subcodigo, erro.http_status),
                       detalhes=detalhes), 502
    if not isinstance(resposta.get("data"), list):
        return jsonify(erro="A Meta não confirmou a busca. Tente novamente."), 502
    locais = limpar_resultados(resposta["data"])
    assinador = assinatura_cliente()
    for local in locais:
        local["assinatura"] = assinador.get_signature(identidade(local)).decode()
    return jsonify(locais)


def validar_locais(campos):
    valores = campos.getlist("localizacoes")
    if not valores:
        raise ValueError("Selecione pelo menos uma localização para anunciar.")
    if len(valores) != 1 or len(valores[0]) > 250000:
        raise ValueError("Seleção de localizações inválida.")
    try:
        itens = json.loads(valores[0])
    except (ValueError, RecursionError):
        raise ValueError("Seleção de localizações inválida.") from None
    geo, nome = montar_geo_locations(itens, assinatura_cliente())
    return itens, {"geo_locations": geo}, nome


def nome_para_resumo(item):
    """Limpa rótulos antigos só na apresentação, sem renomear objetos da Meta."""
    nome = re.sub(r"\b(?:(?:estratégia de )?público aberto|aberto|foco no v[ií]deo)\b",
                  "", item.get("name") or "", flags=re.IGNORECASE)
    nome = re.sub(r"^(?:ADV\+|Advantage\s*\+?\s*Studio)(?=\s*\||$)", "Filareto Ads", nome, flags=re.I)
    partes = (parte.strip(" ·-") for parte in nome.split("|"))
    return " | ".join(filter(None, partes)) or str(item["id"])


def campanha_objetivo(conta, token, objetivo, nome):
    candidatas = []
    for item in paginas_meta(f"{conta}/campaigns", token,
                             "id,account_id,name,objective,status,daily_budget,lifetime_budget",
                             "Busca de campanhas"):
        if item.get("name") != nome or item.get("status") in ("ARCHIVED", "DELETED"):
            continue
        if not item.get("objective") or not item.get("status") or not item.get("id"):
            raise ErroMeta("A Meta não confirmou o objetivo ou status de uma campanha.")
        if str(item.get("account_id")) != conta[4:]:
            raise ErroMeta("A conta da campanha não foi confirmada.")
        if (item["objective"] == objetivo and item["status"] in ("ACTIVE", "PAUSED")
                and regras.propria(banco, conta, item)):
            candidatas.append(item)
    return min(candidatas, key=lambda c: (c["status"] != "ACTIVE", int(c["id"])), default=None)


def mesma_area(targeting, publico):
    geo = targeting.get("geo_locations")
    if not isinstance(geo, dict):
        raise ErroMeta("Não foi possível validar a localização de um conjunto.")
    return not targeting.get("excluded_geo_locations") and areas_iguais(geo, publico["geo_locations"])


def resumo_verba(campanha, grupo):
    for origem, dados in (("compartilhado da campanha", campanha), ("do conjunto", grupo)):
        if not dados:
            continue
        diario = int(dados.get("daily_budget") or 0)
        if diario > 0:
            reais = f"{diario // 100},{diario % 100:02d}"
            return f"Orçamento diário {origem} mantido: R$ {reais}/dia."
        if int(dados.get("lifetime_budget") or 0) > 0:
            return f"Orçamento total {origem} mantido. Não há valor diário fixo."
    return "Orçamento existente mantido. A Meta não informou o valor diário."


def grupo_disponivel(campanha_id, token, publico):
    grupos = {}
    numero = 0
    for item in paginas_meta(f"{campanha_id}/adsets", token,
                             "id,campaign_id,name,status,targeting,end_time,daily_budget,lifetime_budget", "Busca de conjuntos"):
        if item.get("status") in ("DELETED", "ARCHIVED"):
            continue
        if (item.get("status") not in ("ACTIVE", "PAUSED") or not item.get("id")
                or str(item.get("campaign_id")) != campanha_id or not item.get("targeting")):
            raise ErroMeta("Não foi possível confirmar os conjuntos da campanha.")
        if mesma_area(item["targeting"], publico):
            grupos[str(item["id"])] = item
            sufixo = re.search(r"Grupo (\d+)$", item.get("name", ""), re.I)
            if sufixo:
                numero = max(numero, int(sufixo[1]))
    escolhido = min(grupos.values(), key=lambda item: (item["status"] != "ACTIVE", int(item["id"])), default=None)
    return escolhido, max(numero, len(grupos)) + 1


def planejar(conta, token, form, publico, novo):
    nome = regras.nome_campanha(form)
    campanha = campanha_objetivo(conta, token, regras.objetivo_meta(form), nome)
    grupo, numero = grupo_disponivel(str(campanha["id"]), token, publico) if campanha else (None, 1)
    cbo = not campanha or bool(int(campanha.get("daily_budget") or 0) or int(campanha.get("lifetime_budget") or 0))
    alvo = campanha if cbo else grupo
    nivel = "campanha" if cbo else "conjunto"
    atual = int(alvo.get("daily_budget") or 0) if alvo else 0
    if alvo and int(alvo.get("lifetime_budget") or 0):
        raise ErroMeta("A estrutura usa orçamento total. Confira a programação na Meta antes de publicar.")
    resumo = dict(nome=nome, campanha=campanha and campanha["status"], conjunto=grupo and grupo["status"],
                  nivel=nivel, atual=atual or None, novo=novo, alteracao=bool(atual and atual != novo))
    if resumo["alteracao"]:
        resumo["grande"] = novo >= atual * 2 or novo * 2 <= atual
        resumo["escopo"] = [str(g.cliente["id"]) if g.get("cliente") else "admin", conta, nome,
                            regras.objetivo_meta(form), nivel, str(alvo["id"]), atual, novo]
    return campanha, grupo, numero, resumo


def assinatura_verba():
    return URLSafeTimedSerializer(app.secret_key, salt="verba-filareto")


@app.post("/api/pre-checagem")
@protegido
def pre_checagem():
    if not g.get("cliente"):
        return jsonify(erro="Entre com seu acesso de cliente."), 403
    conta, token = conta_publicacao()
    if not conta or not token:
        return jsonify(erro="Configure a conta de anúncios antes de publicar."), 409
    try:
        form = ler_formulario(request.form)
        validar_objetivo(form)
        _, publico, _ = validar_locais(request.form)
        _, _, _, resumo = planejar(conta, token, form, publico, regras.centavos(form["orcamento_diario"]))
        if resumo["alteracao"]:
            resumo["confirmacao"] = assinatura_verba().dumps(resumo.pop("escopo"))
        return jsonify(resumo)
    except ValueError as erro:
        return jsonify(erro=str(erro)), 400
    except ErroMeta as erro:
        mensagem = traduzir_erro_meta(str(erro), erro.codigo, erro.subcodigo, erro.http_status) if erro.http_status else str(erro)
        return jsonify(erro=mensagem, detalhes=ocultar_credenciais(str(erro), token)), 502


def atualizar_verba(plano, alvo, token):
    try:
        confirmado = assinatura_verba().loads(request.form.get("confirmacao_verba", ""), max_age=600)
    except BadData:
        confirmado = None
    if confirmado != plano["escopo"]:
        raise ErroMeta(f"Confirme a mudança de {regras.reais(plano['atual'])} para "
                       f"{regras.reais(plano['novo'])} antes de publicar. Confira novamente a verba atual.")
    resposta = consultar_objeto_meta(requests.post, str(alvo["id"]), token, "Orçamento diário",
                                    data={"daily_budget": plano["novo"]})
    if resposta.get("success") is not True:
        raise ErroMeta("A Meta não confirmou o novo orçamento. Confira o valor antes de reenviar.")
    alvo["daily_budget"] = plano["novo"]


_trava_local = Lock()


@contextmanager
def reservar_publicacao(conta, objetivo):
    """Evita que duas requisições escolham a mesma vaga simultaneamente."""
    aviso = "Já existe uma publicação em andamento. Aguarde e tente novamente."
    if DATABASE_URL:
        with banco() as db:
            linha = db.execute("SELECT pg_try_advisory_xact_lock(hashtext(?),hashtext(?)) AS livre",
                               (conta, objetivo)).fetchone()
            if not linha["livre"]:
                raise ErroMeta(aviso)
            yield
    else:
        if not _trava_local.acquire(blocking=False):
            raise ErroMeta(aviso)
        try:
            yield
        finally:
            _trava_local.release()


def pagina_configurada():
    if session.get("is_admin") is True:
        return DEFAULT_PAGE_ID
    return (dict(g.get("cliente") or {}).get("meta_page_id") or "").strip()


def ler_formulario(campos):
    cliente = dict(g.get("cliente") or {})
    pagina = pagina_configurada()
    form_data = {
        "status_publicacao": "ACTIVE" if campos.getlist("status_publicacao") == ["ACTIVE"] else "PAUSED",
        "page_id": pagina or campos.get("page_id", "").strip(),
        "default_page_id": pagina,
        "titulo_anuncio": campos.get("titulo_anuncio", "").strip(),
        "texto_principal": campos.get("texto_principal", "").strip(),
        "link_destino": campos.get("link_destino", "").strip(),
        "objetivo": campos.get("objetivo", "").strip(),
        "objetivos": OBJETIVOS,
        "whatsapp_modo": campos.get("whatsapp_modo", "api_oficial").strip(),
        "whatsapp_numero": campos.get("whatsapp_numero", cliente.get("whatsapp") or "").strip(),
        "instagram_usuario": campos.get("instagram_usuario", cliente.get("instagram_perfil") or "").strip(),
        "pixel_id": campos.get("pixel_id", "").strip(),
        "sem_pixel": campos.get("sem_pixel") == "1",
        "evento_conversao": campos.get("evento_conversao", "PURCHASE").strip(),
        "eventos": EVENTOS,
        "cta": campos.get("cta", "SHOP_NOW").strip(),
        "opcoes_cta": OPCOES_CTA,
        "poder": campos.getlist("poder"),
        "localizacoes": [],
        "orcamento_diario": campos.get("orcamento_diario", ""),
        "dias": campos.get("dias", ""),
    }

    return form_data


@app.errorhandler(413)
def envio_grande(_erro):
    return render_template_string(
        HTML_TEMPLATE,
        mensagem="O envio passou de 100 MB. Escolha arquivos menores e tente novamente.",
        is_erro=True,
        form=ler_formulario(MultiDict()),
    ), 413


@app.route("/", methods=["GET", "POST"])
@protegido
def index():
    # Werkzeug mantém arquivos grandes em temporários. Feche mesmo em retornos antecipados.
    try:
        return criar_anuncio()
    finally:
        for _, arquivo in request.__dict__.get("files", MultiDict()).items(multi=True):
            arquivo.close()


def criar_anuncio():
    relatorio = []
    alteracao = ""
    detalhes_meta = None
    mensagem = None
    is_erro = False
    etapas = {}
    form_data = ler_formulario(request.form)
    if request.method == "POST":
        status_publicacao = form_data["status_publicacao"]
        try:
            form_data["localizacoes"], publico, local = validar_locais(request.form)
            regras.combinacao(form_data["poder"])
            validar_objetivo(form_data)
        except ValueError as erro:
            return render_template_string(
                HTML_TEMPLATE, mensagem=str(erro), is_erro=True, form=form_data,
            )

        try:
            centavos_dia = regras.centavos(form_data["orcamento_diario"])
            prazo = None
            dias = form_data["dias"].strip()
            if dias:
                if not re.fullmatch("[0-9]+", dias) or int(dias) < 1:
                    raise ValueError
                prazo = timedelta(days=int(dias))
                datetime.now(timezone.utc) + prazo
        except (ValueError, OverflowError):
            return render_template_string(
                HTML_TEMPLATE,
                mensagem="Informe pelo menos R$ 1,00 por dia. Use dias inteiros positivos ou deixe o prazo em branco.",
                is_erro=True,
                form=form_data,
            )

        rotulo_objetivo = OBJETIVOS[form_data["objetivo"]][0]
        account_id, token = conta_publicacao()
        if not re.fullmatch(r"act_[0-9]+", account_id) or not token:
            return render_template_string(
                HTML_TEMPLATE,
                mensagem="Conta de anúncios ou Token não configurados para este cliente.",
                is_erro=True,
                form=form_data,
            )

        etapas = {nome: {"status": "Não executada", "id": ""} for nome in ETAPAS_META}
        try:
            lote = validar_lote(request.files, request.form, form_data)
        except ValueError as erro:
            return render_template_string(
                HTML_TEMPLATE, mensagem=str(erro), is_erro=True, form=form_data, etapas=etapas,
            )

        page_id = form_data["page_id"]
        if not page_id or (g.get("cliente") and not form_data["default_page_id"]):
            paginas = consultar_paginas(account_id, token)
            if paginas and len(paginas) == 1 and not page_id:
                page_id = paginas[0]["id"]
            elif not page_id or not any(p["id"] == page_id for p in paginas or []):
                return render_template_string(
                    HTML_TEMPLATE,
                    detalhes_meta=g.get("falha_recurso", {}).get("detalhes"),
                    mensagem=g.get("falha_recurso", {}).get("erro") or "Não conseguimos confirmar a Página da sua conta. Escolha uma das opções ou peça ao suporte para configurar sua Página.",
                    is_erro=True,
                    form=form_data,
                )
        if not re.fullmatch(r"[0-9]+", page_id):
            return render_template_string(
                HTML_TEMPLATE,
                mensagem="Informe um ID numérico válido para a Página do Facebook.",
                is_erro=True,
                form=form_data,
            )
        form_data["page_id"] = page_id

        titulo = form_data["titulo_anuncio"]
        avisos = []
        g.execucao_meta = uuid4().hex
        etapa_atual = None
        try:
            objetivo_meta, conjunto, destino = configurar_objetivo(form_data, page_id, token, avisos=avisos)
            if destino[2]:
                publico["publisher_platforms"] = ["instagram"]
            with reservar_publicacao(account_id, objetivo_meta):
                etapa_atual = "Campanha"
                campanha, grupo, numero, plano = planejar(account_id, token, form_data, publico, centavos_dia)
                nome_camp = plano["nome"]
                orcamento_campanha = plano["nivel"] == "campanha"
                if campanha:
                    campanha_id = str(campanha["id"])
                    etapas["Campanha"].update(id=campanha_id, status=f"Reutilizada ({campanha['status']})")
                    if plano["alteracao"]:
                        atualizar_verba(plano, campanha if orcamento_campanha else grupo, token)
                        alteracao = (f"Orçamento atualizado de {regras.reais(plano['atual'])} "
                                     f"para {regras.reais(centavos_dia)}.")
                else:
                    campanha_id = criar_objeto_meta(account_id, "campaigns", token, etapa_atual, {
                        "name": nome_camp, "objective": objetivo_meta, "status": "ACTIVE",
                        "special_ad_categories": [], "daily_budget": centavos_dia,
                        "bid_strategy": "LOWEST_COST_WITHOUT_CAP",
                    })
                    etapas["Campanha"].update(id=campanha_id, status="Criada (ACTIVE)")
                    regras.registrar(banco, account_id, campanha_id, nome_camp, objetivo_meta)

                etapa_atual = "Conjunto"
                if grupo:
                    grupo_id = str(grupo["id"])
                    nome_grupo = nome_para_resumo(grupo)
                    etapas["Conjunto"].update(id=grupo_id, status=f"Reutilizado ({grupo['status']})")
                    detalhe = (f"Publicação no conjunto existente de {local}. "
                               f"{resumo_verba(campanha, grupo)} A programação foi mantida.")
                    if grupo.get("end_time"):
                        detalhe += f"\nTérmino do conjunto: {regras.horario(grupo['end_time'])}"
                else:
                    nome_grupo = f"{local} | Grupo {numero}"
                    publico.update(age_min=18, targeting_automation={"advantage_audience": 1})
                    dados_grupo = {
                        "name": nome_grupo, "campaign_id": campanha_id, "billing_event": "IMPRESSIONS",
                        "targeting": publico, **conjunto, "status": "ACTIVE",
                    }
                    termino = "Sem data de término"
                    if prazo:
                        fim_utc = datetime.now(timezone.utc).replace(microsecond=0) + prazo
                        dados_grupo["end_time"] = fim_utc.strftime("%Y-%m-%dT%H:%M:%S%z")
                        termino = regras.horario(fim_utc)
                    if not orcamento_campanha:
                        dados_grupo.update(daily_budget=centavos_dia, bid_strategy="LOWEST_COST_WITHOUT_CAP")
                    grupo_id = criar_objeto_meta(account_id, "adsets", token, etapa_atual, dados_grupo)
                    etapas["Conjunto"].update(id=grupo_id, status="Criado (ACTIVE)")
                    if campanha and orcamento_campanha:
                        verba = resumo_verba(campanha, None)
                    else:
                        origem = "da campanha" if orcamento_campanha else "do conjunto"
                        verba = f"Orçamento diário {origem}: R$ {centavos_dia // 100},{centavos_dia % 100:02d}/dia."
                    detalhe = f"{verba}\nTérmino do conjunto: {termino}"

                bloqueado = any(pai and pai["status"] == "PAUSED" for pai in (grupo, campanha))
                if alteracao:
                    detalhe = alteracao + "\n" + detalhe.replace(" mantido:", ":")
                for pai, rotulo in ((campanha, "Campanha pausada"), (grupo, "Conjunto pausado")):
                    if pai and pai["status"] == "PAUSED":
                        detalhe += "\n" + rotulo + "."
                relatorio = [dict(titulo=item[3]["titulo_anuncio"], estado="Não enviado") for item in lote]
                for item, linha in zip(lote, relatorio):
                    for etapa in ("Upload", "Criativo", "Anúncio"):
                        etapas[etapa].update(id="", status="Não executada")
                    try:
                        publicar_video(account_id, token, page_id, item, destino, grupo_id, status_publicacao, linha)
                    finally:
                        etapa_atual = linha["etapa"]
                        for chave, etapa in (("id", "Upload"), ("criativo", "Criativo"), ("anuncio", "Anúncio")):
                            if linha.get(chave):
                                etapas[etapa].update(id=linha[chave], status="Concluída")
                        # O upload é síncrono. Libere o temporário antes de iniciar o próximo.
                        item[0].close()
                        if item[1]:
                            item[1].close()
                if not grupo and (bloqueado or status_publicacao == "PAUSED"):
                    with banco() as db:
                        regras.acompanhar(db, account_id, {"id": grupo_id}, False)
                if bloqueado:
                    instrucao = ("Abra Meus Anúncios e clique em Ativar." if g.get("cliente")
                                 else "Confira a ativação na Meta.")
                    avisos.append("A entrega está bloqueada por uma campanha ou conjunto reutilizado "
                                  f"que está em pausa. {instrucao}")

            formato = f"{len(lote)} vídeo(s)"
            mensagem = (
                f"Envio concluído em {status_publicacao} para {g.nome}!\n"
                f"Objetivo: {rotulo_objetivo}\nCampanha: {nome_camp}\nConjunto: {nome_grupo}\n"
                f"Criativo: {formato}\n{detalhe}"
            )
        except Exception as erro:
            is_erro = True
            if etapa_atual:
                etapas[etapa_atual]["status"] = "Falhou"
            mensagem = str(erro) if isinstance(erro, ErroMeta) else "Falha interna ao criar a campanha."
            if isinstance(erro, ErroMeta) and (erro.http_status or erro.codigo is not None):
                detalhes_meta = str(erro)
                mensagem = traduzir_erro_meta(detalhes_meta.split(": erro da Meta.")[-1],
                                              erro.codigo, erro.subcodigo, erro.http_status)
            if relatorio and not linha.get("anuncio"):
                linha["estado"] = "Falha em " + linha["etapa"] + ". " + mensagem
                mensagem = "Envio interrompido. Confira o relatório e reenvie apenas os vídeos pendentes."
            if alteracao:
                mensagem += "\n" + alteracao
            if etapas["Campanha"]["id"]:
                mensagem += "\nNenhuma estrutura foi excluída. Confira a Meta antes de reenviar."
        if avisos and is_erro:
            detalhes_meta = "\n".join(filter(None, [detalhes_meta, *avisos]))
        elif avisos:
            mensagem += "\n" + "\n".join(f"Aviso: {aviso}" for aviso in avisos)
        if not is_erro:
            return render_template("sucesso.html", estilos=ESTILOS_SAAS, etapas=etapas,
                                   mensagem=mensagem, detalhe=detalhe, bloqueado=bloqueado,
                                   pausado=status_publicacao == "PAUSED", titulo=titulo, relatorio=relatorio)

    return render_template_string(
        HTML_TEMPLATE, mensagem=mensagem, is_erro=is_erro, form=form_data, etapas=etapas,
        detalhes_meta=detalhes_meta, relatorio=relatorio,
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
