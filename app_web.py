import json
from decimal import Decimal, InvalidOperation
import logging
import math
import secrets
from hmac import compare_digest
from banco_dados import conectar, criar_tabelas
from meus_anuncios import consultar_anuncios, mudar_status, FalhaAnuncio
from functools import wraps
import os
import re
import time
from pathlib import Path, PurePath
from unicodedata import combining, normalize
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

load_dotenv()

DEFAULT_TOKEN = os.getenv("META_ACCESS_TOKEN", "")
DEFAULT_ACCOUNT_ID = os.getenv("META_AD_ACCOUNT_ID", "")
DEFAULT_PAGE_ID = os.getenv("META_PAGE_ID", "").strip()
API_VERSION = "v21.0"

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
ESTADOS_BR = dict(zip(
    "AC AL AP AM BA CE DF ES GO MA MT MS MG PA PB PR PE PI RJ RN RS RO RR SC SP SE TO".split(),
    ("Acre", "Alagoas", "Amapá", "Amazonas", "Bahia", "Ceará", "Distrito Federal",
     "Espírito Santo", "Goiás", "Maranhão", "Mato Grosso", "Mato Grosso do Sul",
     "Minas Gerais", "Pará", "Paraíba", "Paraná", "Pernambuco", "Piauí", "Rio de Janeiro",
     "Rio Grande do Norte", "Rio Grande do Sul", "Rondônia", "Roraima", "Santa Catarina",
     "São Paulo", "Sergipe", "Tocantins"),
))

OPCOES_PUBLICO = {
    "poder_compra": ("Baixo", "Médio", "Alto Padrão", "Geral"),
    "genero": ("Masculino", "Feminino"),
    "localizacao_tipos": ("Brasil", "Estado", "Cidade", "Bairro"),
}
CAMPOS_LOCALIZACAO = {
    "Estado": ("loc_estado", "Ex: AL, SP, RJ"),
    "Cidade": ("loc_cidade", "Ex: Maceió, São Paulo"),
    "Bairro": ("loc_bairro", "Ex: Antares, Ponta Verde"),
}

HTML_TEMPLATE = """
<!doctype html>
<html lang="pt-BR">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#101626">
  <meta name="referrer" content="no-referrer">
  <title>Advantage+ Studio</title>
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
    .topbar, .brand, .badge, .section-title, .row-label, .submit, .summary-title {
      display: flex;
      align-items: center;
    }
    .topbar { justify-content: space-between; gap: 16px; margin-bottom: 30px; }
    .brand { gap: 12px; color: #fff; font-size: 1.1rem; font-weight: 750; }
    .brand-mark, .section-icon, .notice-icon {
      display: grid;
      place-items: center;
      flex: none;
    }
    .brand-mark {
      width: 42px;
      height: 42px;
      border-radius: 13px;
      background: linear-gradient(145deg, #2d77eb, #6348d6);
      box-shadow: 0 6px 18px #0b102660;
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
    .badge {
      gap: 8px;
      padding: 7px 12px;
      border: 1px solid #385c65;
      border-radius: 999px;
      background: #1a323f;
      color: #b8f4dc;
      font-size: .75rem;
      font-weight: 650;
      line-height: 1.35;
    }
    .badge .icon { width: 16px; height: 16px; }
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
    .page-panel [hidden], .media-preview[hidden], .media-preview [hidden] { display: none; }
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
    .pair, .payments { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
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
    .payment {
      display: flex;
      align-items: center;
      gap: 9px;
      min-height: 60px;
      padding: 9px 11px;
      border: 1px solid var(--line);
      border-radius: 11px;
      cursor: pointer;
      transition: background .16s, border-color .16s;
    }
    .payment:has(input:checked) { border-color: #7973e5; background: #f1efff; }
    .payment .icon { color: var(--accent); }
    .payment strong, .payment small, .override strong, .override small { display: block; }
    .payment strong, .override strong { font-size: .85rem; }
    .payment small, .override small { margin-top: 2px; color: var(--muted); font-size: .75rem; line-height: 1.4; }
    .payment input, .override input { flex: none; margin: 0; accent-color: var(--accent); }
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
      .payments { grid-template-columns: minmax(0, 1fr); }
    }
    @media (prefers-reduced-motion: reduce) {
      *, *::before, *::after { animation: none !important; transition: none !important; }
    }
  </style>
</head>
<body>
  <svg class="symbols" xmlns="http://www.w3.org/2000/svg" aria-hidden="true" focusable="false">
    <symbol id="spark" viewBox="0 0 24 24"><path d="M12 2 14.8 9.2 22 12l-7.2 2.8L12 22l-2.8-7.2L2 12l7.2-2.8L12 2Z"/></symbol>
    <symbol id="shield" viewBox="0 0 24 24"><path d="M12 22s8-4 8-11V5l-8-3-8 3v6c0 7 8 11 8 11Z"/><path d="m9 12 2 2 4-4"/></symbol>
    <symbol id="sliders" viewBox="0 0 24 24"><path d="M4 7h4m4 0h8M4 17h8m4 0h4M8 4v6m8 4v6"/></symbol>
    <symbol id="chart" viewBox="0 0 24 24"><path d="M4 4v16h16M8 15l4-4 3 2 5-6"/></symbol>
    <symbol id="pix" viewBox="0 0 24 24"><path d="m12 3 9 9-9 9-9-9 9-9Z"/><path d="m7 12 5-4 5 4-5 4-5-4Z"/></symbol>
    <symbol id="card" viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="3"/><path d="M3 10h18M7 15h3"/></symbol>
    <symbol id="alert" viewBox="0 0 24 24"><path d="M12 3 2 21h20L12 3Zm0 7v4m0 3h.01"/></symbol>
    <symbol id="check" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/></symbol>
    <symbol id="arrow" viewBox="0 0 24 24"><path d="M4 12h15m-6-6 6 6-6 6"/></symbol>
  </svg>

  <div class="shell">
    <nav style="display:flex;align-items:center;flex-wrap:wrap;gap:16px;color:white;margin-bottom:18px;font-size:.9rem">
      <span style="margin-right:auto">{{ g.nome }}
        {% if g.cliente %} · {{ 'Válido até ' ~ (g.cliente.expira_em|data_br) if g.cliente.expira_em else 'Vitalício' }}{% endif %}
      </span>
      {% if session.is_admin %}<a style="color:white" href="/admin">Voltar ao painel</a>{% endif %}
      {% if g.cliente %}<a style="color:white;font-weight:700" href="{{ url_for('meus_anuncios') }}">Meus Anúncios</a>{% endif %}
      <a style="color:white;padding:6px 12px;border:1px solid #ffffff60;border-radius:8px" href="/logout">Sair</a>
    </nav>
    <header class="topbar">
      <div class="brand">
        <span class="brand-mark"><svg class="icon" aria-hidden="true"><use href="#spark"/></svg></span>
        <span>Advantage+ Studio</span>
      </div>
      <span class="badge">
        <svg class="icon" aria-hidden="true"><use href="#shield"/></svg>
        Proteção de Trilha
      </span>
    </header>

    <main class="workspace">
      <div class="intro">
        <h1>Configurar campanha</h1>
        <p>Planeje o orçamento e escolha como publicar sua campanha na Meta.</p>
      </div>

      {% if mensagem %}
        {% set aviso_trilha = is_erro and mensagem.startswith('Trilha já existente') %}
        <section class="notice{% if aviso_trilha %} warning{% elif is_erro %} error{% endif %}" role="{{ 'alert' if is_erro else 'status' }}">
          <span class="notice-icon">
            <svg class="icon" aria-hidden="true"><use href="{{ '#alert' if is_erro else '#check' }}"/></svg>
          </span>
          <div>
            <h2>{{ 'Trilha já cadastrada' if aviso_trilha else ('Criação do anúncio incompleta' if is_erro and etapas else ('Não foi possível criar a campanha' if is_erro else 'Anúncio criado com sucesso')) }}</h2>
            <p>{{ mensagem }}</p>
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

      <div class="layout">
        <section aria-labelledby="details-title">
          <div class="section-title">
            <span class="section-icon"><svg class="icon" aria-hidden="true"><use href="#sliders"/></svg></span>
            <h2 id="details-title">Detalhes da campanha</h2>
          </div>

          <form method="post" enctype="multipart/form-data" id="campaign-form">
            <input type="hidden" name="codigo" value="{{ g.codigo }}">
            {% set objetivo_ativo = form.objetivo if form.objetivo in form.objetivos else 'whatsapp' %}
            <fieldset class="audience">
              <legend>Qual é o objetivo da campanha?</legend>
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

            {% for campo, titulo in (('poder_compra', 'Poder de Compra'), ('genero', 'Gênero'), ('localizacao_tipos', 'Localização')) %}
              <fieldset class="audience" data-audience data-error="Selecione pelo menos uma opção em {{ titulo }}.">
                <legend>{{ titulo }}</legend>
                <div class="audience-options">
                  {% for opcao in form.opcoes_publico[campo] %}
                    <label class="audience-option">
                      <input type="checkbox" name="{{ campo }}" value="{{ opcao }}" aria-describedby="{{ campo }}-erro"{% if opcao in form[campo] %} checked{% endif %}>
                      <svg class="icon" viewBox="0 0 24 24" aria-hidden="true">
                        <rect x="3" y="3" width="18" height="18" rx="5"/>
                        <path class="tick" d="m7 12 3 3 7-7"/>
                      </svg>
                      {{ opcao }}
                    </label>
                  {% endfor %}
                </div>
                <p class="audience-error" id="{{ campo }}-erro" hidden></p>

                {% if campo == 'localizacao_tipos' %}
                  {% for tipo, (nome, exemplo) in form.campos_localizacao.items() %}
                    {% set selecionado = tipo in form.localizacao_tipos %}
                    <div class="location-detail{% if tipo == 'Bairro' %} pair{% else %} field{% endif %}" data-location="{{ tipo }}"{% if not selecionado %} hidden{% endif %}>
                      {% if tipo == 'Bairro' %}<div class="field">{% endif %}
                        <label for="{{ nome }}">{{ tipo }}</label>
                        <input id="{{ nome }}" name="{{ nome }}" type="text" placeholder="{{ exemplo }}" value="{{ form[nome] }}"{% if selecionado %} required{% else %} disabled{% endif %}>
                      {% if tipo == 'Bairro' %}
                        </div>
                        <div class="field">
                          <label for="loc_raio_km">Raio (km)</label>
                          <input id="loc_raio_km" name="loc_raio_km" type="number" min="1" max="80" value="{{ form.loc_raio_km }}" placeholder="3"{% if not selecionado %} disabled{% endif %}>
                        </div>
                      {% endif %}
                    </div>
                  {% endfor %}
                {% endif %}
              </fieldset>
              {% if campo == 'genero' %}
                <div class="pair" style="grid-template-columns: repeat(2, minmax(0, 1fr))">
                  <div class="field">
                    <label for="age_min">Idade mínima</label>
                    <input id="age_min" name="age_min" type="number" min="18" max="65" value="{{ form.age_min }}">
                  </div>
                  <div class="field">
                    <label for="age_max">Idade máxima</label>
                    <input id="age_max" name="age_max" type="number" min="18" max="65" value="{{ form.age_max }}">
                  </div>
                </div>
              {% endif %}
            {% endfor %}
            <noscript>Ative o JavaScript para exibir os campos de localização ao selecionar Estado, Cidade ou Bairro.</noscript>

            <div class="pair">
              <div class="field">
                <label for="valor_total">Valor total (R$)</label>
                <input id="valor_total" type="number" step="0.01" min="1" name="valor_total" value="{{ form.valor_total }}" placeholder="300,00" inputmode="decimal" required>
              </div>
              <div class="field">
                <label for="dias">Duração em dias</label>
                <input id="dias" type="number" min="1" name="dias" value="{{ form.dias }}" placeholder="5" inputmode="numeric" required>
                <div class="chips" id="dias-chips" role="group" aria-label="Atalhos de duração em dias" hidden>
                  {% for dias in (3, 5, 7, 15, 30) %}
                    <button class="chip" type="button" data-target="dias" data-value="{{ dias }}" aria-pressed="false">{{ dias }}d</button>
                  {% endfor %}
                </div>
              </div>
            </div>

            <section class="page-panel" aria-labelledby="creative-title">
              <h2 id="creative-title">Página do criativo</h2>
              <div class="field" id="page-manual">
                <label for="page_id">ID da Página do Facebook</label>
                <input type="text" id="page_id" name="page_id" inputmode="numeric" value="{{ form.page_id }}" data-default="{{ form.default_page_id }}" aria-describedby="page-note">
              </div>
              <div class="field" id="page-options" hidden>
                <label for="page-select">Página do Facebook</label>
                <select id="page-select"></select>
              </div>
              <div class="page-detected" id="page-detected" hidden>
                <svg class="icon" aria-hidden="true"><use href="#check"/></svg>
                <span>Página detectada automaticamente: <strong id="page-name"></strong></span>
                <a href="#page_id" id="page-edit">Alterar</a>
              </div>
              <p class="page-note" id="page-note" role="status">Consultando as Páginas disponíveis…</p>
            </section>

            <section class="page-panel" aria-labelledby="media-title">
              <h2 id="media-title">Criativo do anúncio</h2>
              <div class="field">
                <label for="criativo_arquivo">Criativo (Imagem ou Vídeo)</label>
                <input id="criativo_arquivo" type="file" name="criativo_arquivo" accept=".jpg,.jpeg,.png,.webp,.mp4,.mov" aria-describedby="media-help" required>
                <p class="page-note" id="media-help">JPG, PNG, WEBP, MP4 ou MOV. Envio de até 100 MB no total. Selecione um arquivo para criar o anúncio.</p>
              </div>
              <div class="field" id="video-cover" hidden>
                <label for="capa_video">Capa do vídeo (opcional — se vazio, usa a miniatura automática da Meta)</label>
                <input id="capa_video" type="file" name="capa_video" accept=".jpg,.jpeg,.png,.webp" disabled>
              </div>
              <figure class="media-preview" data-media-preview hidden>
                <img alt="Prévia da imagem do anúncio" hidden>
                <video controls muted playsinline preload="metadata" aria-label="Prévia do vídeo do anúncio" hidden></video>
                <figcaption></figcaption>
                <span class="ad-cta" data-cta-preview></span>
              </figure>
              <div class="field">
                <label for="titulo_anuncio">Título do anúncio</label>
                <input id="titulo_anuncio" name="titulo_anuncio" value="{{ form.titulo_anuncio }}">
              </div>
              <div class="field">
                <label for="texto_principal">Texto principal</label>
                <textarea id="texto_principal" name="texto_principal" rows="3">{{ form.texto_principal }}</textarea>
              </div>
              <div class="objective-fields" data-objective="whatsapp"{% if objetivo_ativo != 'whatsapp' %} hidden{% endif %}>
                <div class="field">
                  <label for="whatsapp_modo">Modo do WhatsApp</label>
                  <select id="whatsapp_modo" name="whatsapp_modo">
                    <option value="api_oficial">WhatsApp Business vinculado à Página (Engajamento / Conversas)</option>
                    <option value="link_direto"{% if form.whatsapp_modo == 'link_direto' %} selected{% endif %}>Link direto wa.me (não exige vínculo na Página)</option>
                  </select>
                </div>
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
                  <label for="link_destino">Link da Página de Vendas / Checkout</label>
                  <input id="link_destino" name="link_destino" type="url" value="{{ form.link_destino }}" placeholder="https://seusite.com/oferta"{% if objetivo_ativo == 'venda_digital' %} required{% else %} disabled{% endif %}>
                </div>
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
                  <span>Anunciar sem Pixel (otimizar para cliques no link)</span>
                </label>
                <div class="field">
                  <label for="evento_conversao">Evento de conversão</label>
                  <select id="evento_conversao" name="evento_conversao">
                    {% for id, rotulo in form.eventos.items() %}
                      <option value="{{ id }}"{% if form.evento_conversao == id %} selected{% endif %}>{{ rotulo }}</option>
                    {% endfor %}
                  </select>
                </div>
                <div class="field">
                  <label for="cta">Chamada para ação</label>
                  <select id="cta" name="cta">
                    {% for id, rotulo in form.opcoes_cta.items() %}
                      <option value="{{ id }}"{% if form.cta == id %} selected{% endif %}>{{ rotulo }}</option>
                    {% endfor %}
                  </select>
                </div>
              </div>
            </section>

            <fieldset>
              <legend>Modo de cobrança</legend>
              <div class="payments">
                <label class="payment">
                  <input type="radio" name="cobranca" value="pre_pago" {% if form.cobranca != 'pos_pago' %}checked{% endif %}>
                  <svg class="icon" aria-hidden="true"><use href="#pix"/></svg>
                  <span><strong>Pré-pago</strong><small>Pix</small></span>
                </label>
                <label class="payment">
                  <input type="radio" name="cobranca" value="pos_pago" {% if form.cobranca == 'pos_pago' %}checked{% endif %}>
                  <svg class="icon" aria-hidden="true"><use href="#card"/></svg>
                  <span><strong>Pós-pago</strong><small>Cartão de crédito</small></span>
                </label>
              </div>
            </fieldset>

            <div class="field">
              <label for="status_publicacao">Status ao publicar</label>
              <select id="status_publicacao" name="status_publicacao" aria-describedby="aviso-publicacao">
                <option value="PAUSED"{% if form.status_publicacao != 'ACTIVE' %} selected{% endif %}>Criar pausada (Recomendado)</option>
                <option value="ACTIVE"{% if form.status_publicacao == 'ACTIVE' %} selected{% endif %}>Publicar ativa (No ar)</option>
              </select>
              <small id="aviso-publicacao">Uma campanha ativa pode começar a gerar gastos assim que a Meta liberar a veiculação.</small>
            </div>

            <label class="override">
              <input type="checkbox" name="forcar_trilha" value="1"{% if form.forcar_trilha %} checked{% endif %}>
              <svg class="icon" aria-hidden="true"><use href="#shield"/></svg>
              <span>
                <strong>Criar nova campanha mesmo se já existir</strong>
                <small>Permite criar outra campanha com a mesma trilha neste envio.</small>
              </span>
            </label>

            <button class="submit" type="submit">
              <span class="spinner" aria-hidden="true"></span>
              <span id="submit-label">Criar campanha</span>
              <svg class="icon" aria-hidden="true"><use href="#arrow"/></svg>
            </button>
          </form>
        </section>

        <aside class="summary" aria-labelledby="summary-title">
          <div class="summary-title">
            <svg class="icon" aria-hidden="true"><use href="#chart"/></svg>
            <h2 id="summary-title">Resumo da campanha</h2>
          </div>
          <dl aria-live="polite">
            <div><dt>Objetivo</dt><dd id="objective-preview">—</dd></div>
            <div><dt>Destino</dt><dd id="destination-preview">—</dd></div>
            <div><dt>Poder de Compra</dt><dd id="power-preview">—</dd></div>
            <div><dt>Gênero</dt><dd id="gender-preview">—</dd></div>
            <div><dt>Localização</dt><dd id="location-preview">—</dd></div>
            <div>
              <dt>Orçamento diário estimado</dt>
              <dd class="daily" id="daily-preview">—</dd>
            </div>
            <div>
              <dt>Período estimado</dt>
              <dd id="date-preview">—</dd>
            </div>
            <div>
              <dt>Modo de cobrança</dt>
              <dd id="payment-preview">{{ 'Pós-pago (Cartão)' if form.cobranca == 'pos_pago' else 'Pré-pago (Pix)' }}</dd>
            </div>
          </dl>
          <figure class="media-preview" data-media-preview hidden>
            <img alt="Resumo da imagem do anúncio" hidden>
            <video controls muted playsinline preload="metadata" aria-label="Resumo do vídeo do anúncio" hidden></video>
            <figcaption></figcaption>
          </figure>
          <span class="ad-cta" data-cta-preview></span>
        </aside>
      </div>
    </main>

  </div>

  <script>
    const form = document.querySelector('#campaign-form');
    const total = form.elements.valor_total;
    const days = form.elements.dias;
    const chips = form.querySelectorAll('.chip');
    const creativeFile = form.elements.criativo_arquivo;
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
      const isImage = Boolean(file && imageExtension.test(file.name));
      const cover = isVideo ? videoCover.files[0] : null;
      const supportedCover = Boolean(cover && imageExtension.test(cover.name));
      coverField.hidden = !isVideo;
      videoCover.disabled = !isVideo;
      const tooLarge = (file?.size || 0) + (cover?.size || 0) >= 100 * 1024 * 1024;
      creativeFile.setCustomValidity(
        file && !isImage && !isVideo ? 'Selecione JPG, JPEG, PNG, WEBP, MP4 ou MOV.' :
        tooLarge ? 'O envio deve ter até 100 MB no total.' : ''
      );
      videoCover.setCustomValidity(cover && !supportedCover ? 'Selecione uma imagem JPG, JPEG, PNG ou WEBP.' : '');
      for (const name of ['titulo_anuncio', 'texto_principal']) {
        form.elements[name].required = Boolean(file);
      }

      if (mediaUrl) URL.revokeObjectURL(mediaUrl);
      if (coverUrl) URL.revokeObjectURL(coverUrl);
      mediaUrl = isImage || isVideo ? URL.createObjectURL(file) : '';
      coverUrl = supportedCover ? URL.createObjectURL(cover) : '';
      for (const preview of mediaPreviews) {
        const image = preview.querySelector('img');
        const video = preview.querySelector('video');
        preview.hidden = !mediaUrl;
        image.hidden = !isImage;
        video.hidden = !isVideo;
        if (isImage) image.src = mediaUrl;
        else image.removeAttribute('src');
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
    const pageDetected = document.querySelector('#page-detected');
    const pageName = document.querySelector('#page-name');
    const pageNote = document.querySelector('#page-note');
    let pageTimer;
    let pageRequest;
    let lastCode = license.value.trim();
    let lookedUpCode = '';

    function showPageMode(mode, note = '') {
      pageManual.hidden = mode !== 'manual';
      pageOptions.hidden = mode !== 'select';
      pageDetected.hidden = mode !== 'detected';
      pageNote.textContent = note;
    }

    async function findPages(code) {
      const controller = new AbortController();
      pageRequest = controller;
      showPageMode('manual', 'Buscando Páginas do Facebook…');
      try {
        const response = await fetch({{ url_for('api_paginas')|tojson }}, {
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
        if (pageRequest !== controller || code !== license.value.trim()) return;
        if (!response.ok || !result.ok) throw new Error('Falha na busca de Páginas');
        const pages = result.pages;
        const defaultId = result.default_page_id || '';
        if (pages.length === 1) {
          pageId.value = pages[0].id;
          pageName.textContent = pages[0].name;
          showPageMode('detected');
        } else if (pages.length > 1) {
          pageSelect.replaceChildren(...pages.map(page => new Option(page.name, page.id)));
          pageSelect.value = pages.find(page => page.id === defaultId)?.id || pages[0].id;
          pageId.value = pageSelect.value;
          showPageMode('select');
        } else {
          pageId.value ||= defaultId;
          showPageMode('manual', 'Não foi possível detectar uma Página automaticamente. Informe o ID.');
        }
        lookedUpCode = code;
      } catch (error) {
        if (pageRequest !== controller || controller.signal.aborted) return;
        pageId.value ||= pageId.dataset.default;
        showPageMode('manual', 'Não foi possível detectar uma Página automaticamente. Informe o ID.');
      } finally {
        if (pageRequest === controller) pageRequest = null;
      }
    }

    function schedulePageLookup() {
      clearTimeout(pageTimer);
      const code = license.value.trim();
      if (code !== lastCode) {
        pixelRequest?.abort();
        pixelRequest = null;
        pixelMode = 'manual';
        pixelId.value = '';
        pixelNote.textContent = '';
        updateObjective();
        pageRequest?.abort();
        pageRequest = null;
        lookedUpCode = '';
        lastCode = code;
        pageId.value = '';
        showPageMode('manual', 'Consultando as Páginas disponíveis…');
      }
      if (!code || code === lookedUpCode || pageRequest) return;
      pageTimer = setTimeout(() => {
        findPages(code);
        findPixels(code);
      }, 350);
    }

    license.addEventListener('input', schedulePageLookup);
    license.addEventListener('blur', schedulePageLookup);
    pageSelect.addEventListener('change', () => { pageId.value = pageSelect.value; });
    document.querySelector('#page-edit').addEventListener('click', (event) => {
      event.preventDefault();
      showPageMode('manual');
      pageId.focus();
    });
    schedulePageLookup();
    const audienceGroups = form.querySelectorAll('[data-audience]');
    const locationDetails = form.querySelectorAll('[data-location]');
    const powerPreview = document.querySelector('#power-preview');
    const genderPreview = document.querySelector('#gender-preview');
    const locationPreview = document.querySelector('#location-preview');
    const submit = form.querySelector('[type="submit"]');
    const submitLabel = document.querySelector('#submit-label');
    const publicationStatus = form.elements.status_publicacao;
    function updateSubmitLabel() {
      submitLabel.textContent = publicationStatus.value === 'ACTIVE'
        ? 'Publicar campanha ativa' : 'Criar campanha pausada';
    }
    publicationStatus.addEventListener('change', updateSubmitLabel);
    updateSubmitLabel();
    const dailyPreview = document.querySelector('#daily-preview');
    const datePreview = document.querySelector('#date-preview');
    const paymentPreview = document.querySelector('#payment-preview');
    const money = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' });
    const date = new Intl.DateTimeFormat('pt-BR');

    function selectedOptions(name) {
      return Array.from(form.querySelectorAll('input[name="' + name + '"]:checked'), input => input.value);
    }

    function updateAudience() {
      for (const group of audienceGroups) {
        const first = group.querySelector('input[type="checkbox"]');
        const hasChoice = group.querySelector('input[type="checkbox"]:checked') !== null;
        first.setCustomValidity(hasChoice ? '' : group.dataset.error);
        if (hasChoice) {
          const error = group.querySelector('.audience-error');
          error.hidden = true;
          error.textContent = '';
        }
      }

      const locations = selectedOptions('localizacao_tipos');
      const labels = locations.includes('Brasil') ? ['Brasil'] : [];
      for (const detail of locationDetails) {
        const active = locations.includes(detail.dataset.location);
        const text = detail.querySelector('input[type="text"]');
        const radius = detail.querySelector('input[type="number"]');
        detail.hidden = !active;
        text.disabled = !active;
        text.required = active;
        const value = text.value.trim();
        text.setCustomValidity(active && !value ? 'Preencha este campo.' : '');
        if (radius) radius.disabled = !active;
        if (active) {
          let label = detail.dataset.location;
          if (value) label += ': ' + value;
          if (radius) {
            if (!radius.validity.badInput && radius.validity.valid) label += ' (' + (radius.value || '3') + ' km)';
          }
          labels.push(label);
        }
      }
      powerPreview.textContent = selectedOptions('poder_compra').join(' / ') || '—';
      genderPreview.textContent = selectedOptions('genero').join(' + ') || '—';
      locationPreview.textContent = labels.join(' • ') || '—';
    }

    function updatePreview() {
      updateObjective();
      updateAudience();
      const duration = days.valueAsNumber;
      const amount = total.valueAsNumber;
      const validDays = Number.isInteger(duration) && duration > 0;
      const estimate = amount / duration;
      dailyPreview.textContent = validDays && amount > 0 && Number.isFinite(estimate)
        ? money.format(estimate) + '/dia' : '—';

      const start = new Date();
      const end = new Date(start);
      if (validDays) end.setDate(start.getDate() + duration);
      datePreview.textContent = validDays && Number.isFinite(end.getTime())
        ? 'Hoje (' + date.format(start) + ') a ' + date.format(end) : '—';

      paymentPreview.textContent = form.elements.cobranca.value === 'pos_pago'
        ? 'Pós-pago (Cartão)' : 'Pré-pago (Pix)';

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
    form.addEventListener('invalid', (event) => {
      const group = event.target.closest('[data-audience]');
      if (!group || event.target.type !== 'checkbox') return;
      const error = group.querySelector('.audience-error');
      error.textContent = group.dataset.error;
      error.hidden = false;
    }, true);
    form.addEventListener('input', updatePreview);
    form.addEventListener('change', updatePreview);
    form.addEventListener('submit', (event) => {
      if (submit.disabled) {
        event.preventDefault();
        return;
      }
      if (publicationStatus.value === 'ACTIVE' && !window.confirm(
        'Publicar a campanha, o conjunto e o anúncio como ativos? A veiculação poderá gerar gastos assim que a Meta aprovar o anúncio.'
      )) {
        event.preventDefault();
        return;
      }
      submit.disabled = true;
      submitLabel.textContent = 'Criando campanha na Meta...';
      form.setAttribute('aria-busy', 'true');
    });
    window.addEventListener('pageshow', () => {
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
<title>Advantage+ Studio · Acessos</title>
<style>{{ estilos|safe }}
.acesso {width:min(1280px,94%);margin:auto;padding:5vh 0}
.acesso.login {max-width:430px;padding-top:14vh}
.bloco {background:white;padding:24px;border-radius:18px;margin-bottom:18px}
.acesso h1,.acesso h2 {margin:8px 0 20px;color:#151b31;font-size:1.45rem}
.acesso h2 {font-size:1.1rem}
.marca {color:#4745c7;font-weight:800;letter-spacing:.06em}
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
<div class="marca">Advantage+ Studio</div>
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
{% macro campo_conta(valor='') %}
<label class="field">ID da Conta de Anúncios (Meta)
<input name="meta_ad_account_id" value="{{ valor or '' }}" placeholder="act_123456789 ou 123456789"
       autocomplete="off" spellcheck="false"></label>
{% endmacro %}
<form method="post" class="linha novo">
<input type="hidden" name="csrf" value="{{ session.csrf }}">
<label class="field">Nome do Cliente<input name="nome" required></label>
<label class="field">WhatsApp (opcional)<input name="whatsapp" type="tel"></label>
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
{{ campo_conta(c.meta_ad_account_id) }}
<button class="principal" name="acao" value="salvar_conta">Salvar conta</button>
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
<h1>{{ 'Acesso do Produtor' if modo == 'produtor' else 'Entrar na ferramenta' }}</h1>
{% for msg in get_flashed_messages() %}<p class="aviso" role="alert">{{ msg }}</p>{% endfor %}
<form method="post">
{% if modo == 'produtor' %}
<label class="field">Usuário<input name="usuario" autocomplete="username" required autofocus></label>
<label class="field">Senha<input name="senha" type="password" autocomplete="current-password" required></label>
{% else %}
<label class="field">Código de Acesso<input name="codigo" placeholder="ADS-XXXX-XX" spellcheck="false" required autofocus></label>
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
    if cliente["expira_em"] and cliente["expira_em"] < date.today().isoformat():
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
                       (datetime.now().isoformat(" ", "seconds"), cliente["id"]))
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
    return datetime.fromisoformat(valor).strftime("%d/%m/%Y" if len(valor) == 10 else "%d/%m/%Y %H:%M")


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
    hoje = date.today()
    if acao in ("gerar", "salvar_conta"):
        conta = normalizar_account_id(request.form.get("meta_ad_account_id", "").lower())
        if conta and not re.fullmatch(r"act_[0-9]+", conta):
            return "ID da conta inválido. Use apenas números ou act_ seguido de números."
        if acao == "salvar_conta":
            cliente_id = request.form.get("id", type=int)
            if not cliente_id or cliente_id < 1:
                abort(400)
            atualizado = db.execute("UPDATE clientes SET meta_ad_account_id=? WHERE id=?",
                                    (conta or None, cliente_id))
            if not atualizado.rowcount:
                return "Cliente não encontrado."
            return "Conta Meta atualizada." if conta else "ID da conta removido do cadastro."
    if acao == "gerar":
        nome = request.form.get("nome", "").strip()
        whatsapp = request.form.get("whatsapp", "").strip()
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
                (nome,whatsapp,codigo,expira_em,criado_em,meta_ad_account_id)
                VALUES (?,?,?,?,?,?) ON CONFLICT(codigo) DO NOTHING""",
                (nome, whatsapp, codigo, fim, datetime.now().isoformat(" ", "seconds"), conta or None))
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
            f"https://graph.facebook.com/v24.0/{conta}/insights",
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
    return render_template("meus_anuncios.html", estilos=ESTILOS_SAAS)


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
            return jsonify(consultar_anuncios(conta, token, periodo, cursor))
        anuncio = request.form.get("id", "")
        status = request.form.get("status", "")
        if not re.fullmatch(r"[0-9]{1,30}", anuncio) or status not in ("ACTIVE", "PAUSED"):
            return jsonify(erro="Anúncio ou status inválido."), 400
        return jsonify(mudar_status(conta, token, anuncio, status))
    except FalhaAnuncio as erro:
        return jsonify(erro=str(erro)), erro.codigo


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
    if vinculadas:
        return vinculadas
    alternativas = listar_recursos_meta("me/accounts", token)
    return alternativas if alternativas is not None else vinculadas


@app.post("/api/paginas")
@protegido
def api_paginas():
    resultado = {"ok": False, "pages": [], "default_page_id": DEFAULT_PAGE_ID}
    account_id = DEFAULT_ACCOUNT_ID
    token = DEFAULT_TOKEN
    if not account_id or not token:
        return jsonify(resultado), 422

    paginas = consultar_paginas(account_id, token)
    if paginas is None:
        resultado["erro"] = "Não foi possível consultar as Páginas na Meta."
        return jsonify(resultado), 502

    resultado.update(ok=True, pages=paginas)
    return jsonify(resultado)


@app.post("/api/pixels")
@protegido
def api_pixels():
    conta = normalizar_account_id(DEFAULT_ACCOUNT_ID)
    token = DEFAULT_TOKEN
    if not conta or not token:
        return jsonify(ok=False, pixels=[], erro="Conta Meta não configurada."), 422

    pixels = listar_recursos_meta(f"{conta}/adspixels", token)
    if pixels is None:
        return jsonify(ok=False, pixels=[], erro="Não foi possível consultar os Pixels na Meta."), 502
    return jsonify(ok=True, pixels=pixels, erro="")


def consultar_status_financeiro(account_id, token):
    """Lê funding_source_details (saldo pré-pago exibido) e balance da conta."""
    url = f"https://graph.facebook.com/{API_VERSION}/{account_id}"
    params = {"fields": "balance,funding_source_details", "access_token": token}
    try:
        resp = requests.get(url, params=params, timeout=15).json()
        if "error" in resp:
            return None, None
        detalhes = resp.get("funding_source_details", {})
        display_saldo = detalhes.get("display_string")
        balance_reais = int(resp.get("balance", 0)) / 100
        return display_saldo, balance_reais
    except requests.RequestException:
        return None, None


def buscar_campanha_por_trilha(account_id, token, trilha):
    """Evita misturar públicos verificando se já existe campanha para a trilha."""
    url = f"https://graph.facebook.com/{API_VERSION}/{account_id}/campaigns"
    params = {"fields": "id,name,status", "access_token": token}
    try:
        resp = requests.get(url, params=params, timeout=15).json()
        for camp in resp.get("data", []):
            if trilha.lower() in camp.get("name", "").lower():
                return camp
    except requests.RequestException:
        return None
    return None


class ErroMeta(Exception):
    def __init__(self, mensagem, *, codigo=None, subcodigo=None, http_status=None):
        super().__init__(mensagem)
        self.codigo = str(codigo)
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
        raise ValueError("Selecione uma imagem ou um vídeo para criar o anúncio. Nenhum objeto foi enviado à Meta.")
    extensao = PurePath(arquivo.filename).suffix.lower()
    if extensao not in FORMATOS_IMAGEM and extensao not in FORMATOS_VIDEO:
        raise ValueError("Selecione um criativo JPG, JPEG, PNG, WEBP, MP4 ou MOV.")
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


def consultar_objeto_meta(metodo, recurso, token, etapa, *, timeout=15, **kwargs):
    url = f"https://graph.facebook.com/{API_VERSION}/{recurso}"
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"Bearer {token}"
    payload = kwargs.get("data", kwargs.get("params"))
    if isinstance(payload, UploadMultipart):
        payload = {**payload.metadados, "bytes": payload.tamanho}

    try:
        resposta = metodo(url, headers=headers, timeout=timeout, allow_redirects=False, **kwargs)
    except requests.RequestException as erro:
        registrar_meta(etapa, recurso, payload, None, {"falha": str(erro)}, token)
        raise ErroMeta(f"{etapa}: falha na conexão com a Meta.") from None

    try:
        dados = resposta.json()
    except ValueError:
        registrar_meta(etapa, recurso, payload, resposta.status_code, {"corpo": resposta.text}, token)
        raise ErroMeta(f"{etapa}: a Meta retornou uma resposta inválida (HTTP {resposta.status_code}).",
                       http_status=resposta.status_code) from None

    registrar_meta(etapa, recurso, payload, resposta.status_code, dados, token)
    if not isinstance(dados, dict):
        raise ErroMeta(f"{etapa}: a Meta retornou uma resposta inválida.", http_status=resposta.status_code)
    erro = dados.get("error")
    if isinstance(erro, dict):
        campos = ("message", "error_user_title", "error_user_msg", "code", "error_subcode")
        detalhes = [f"error.{campo}: {ocultar_credenciais(str(erro[campo]), token)}"
                    for campo in campos if erro.get(campo) is not None]
        raise ErroMeta(
            "\n".join([f"{etapa} (HTTP {resposta.status_code}): erro da Meta.", *detalhes]),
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
                params={"fields": "id,name,whatsapp_number"},
            )
        except ErroMeta as erro:
            bloqueios = {"102", "190", "368", "5258005"}
            if (erro.codigo in bloqueios or erro.subcodigo in bloqueios
                    or erro.http_status == 401 or (erro.http_status == 403 and erro.codigo != "100")):
                raise
            if erro.codigo == "100":
                avisos.append(
                    "Pré-checagem do WhatsApp ignorada (erro 100). Verifique a permissão "
                    "pages_read_engagement ou Page Public Content Access. Prosseguindo com a criação."
                )
            else:
                avisos.append(f"Pré-checagem do WhatsApp inconclusiva. Prosseguindo com a criação. {erro}")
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


def normalizar_local(valor):
    return "".join(
        char for char in normalize("NFKD", valor.casefold()) if not combining(char)
    ).strip()


def buscar_local_meta(token, nome, tipos, estado="", cidade="", chave_cidade=""):
    params = {
        "type": "adgeolocation", "q": nome, "country_code": "BR",
        "location_types": json.dumps(tipos), "add_location_coords": "true",
    }
    if chave_cidade:
        params["key"] = chave_cidade
    resultado = consultar_objeto_meta(
        requests.get, "search", token, "Busca de localização", params=params,
    )
    correspondencias = []
    nome_normalizado = normalizar_local(nome)
    estado_normalizado = normalizar_local(ESTADOS_BR.get(estado.upper(), estado))
    for item in resultado.get("data") or []:
        if not isinstance(item, dict) or item.get("country_code") != "BR" or not item.get("key"):
            continue
        if item.get("type") not in tipos:
            continue
        exato = normalizar_local(str(item.get("name") or "")) == nome_normalizado
        if not exato and item["type"] != "city":
            continue
        regiao = str(item.get("region") or "")
        mesma_uf = normalizar_local(ESTADOS_BR.get(regiao.upper(), regiao)) == estado_normalizado
        municipio = item.get("city") or ""
        if item["type"] != "city" and estado and regiao and not mesma_uf:
            continue
        if cidade and municipio and normalizar_local(str(municipio)) != normalizar_local(cidade):
            continue
        correspondencias.append(((exato, bool(estado) and mesma_uf), item))
    if not correspondencias:
        return None
    return max(correspondencias, key=lambda par: par[0])[1]


def montar_targeting(form, token, avisos):
    tipos = form["localizacao_tipos"]
    geo = {"countries": ["BR"]} if "Brasil" in tipos else {}
    estado = form["loc_estado"] if "Estado" in tipos else ""
    estado = ESTADOS_BR.get(estado.upper(), estado)
    cidade = form["loc_cidade"] if "Cidade" in tipos else ""
    chave_cidade = ""
    for tipo in ("Estado", "Cidade", "Bairro"):
        if tipo not in tipos:
            continue
        nome = {"Estado": estado, "Cidade": cidade, "Bairro": form["loc_bairro"]}[tipo]
        try:
            if tipo == "Estado":
                local = buscar_local_meta(token, nome, ["region"])
                if local:
                    geo["regions"] = [{"key": str(local["key"])}]
                    continue
            elif tipo == "Cidade":
                local = buscar_local_meta(token, nome, ["city"], estado=estado)
                if local:
                    chave_cidade = str(local["key"])
                    geo["cities"] = [{"key": chave_cidade, "radius": 17, "distance_unit": "kilometer"}]
                    continue
            else:
                local = buscar_local_meta(
                    token, nome, ["neighborhood", "subcity"], estado=estado, cidade=cidade, chave_cidade=chave_cidade,
                )
                if local and local.get("latitude") is not None and local.get("longitude") is not None:
                    geo["custom_locations"] = [{
                        "latitude": local["latitude"], "longitude": local["longitude"],
                        "radius": int(form["loc_raio_km"] or "3"), "distance_unit": "kilometer",
                    }]
                    continue
        except ErroMeta as erro:
            avisos.append(f"{tipo} {nome}: {erro}")
        else:
            avisos.append(f"{tipo} {nome}: a Meta não encontrou uma correspondência utilizável.")
    if not geo:
        geo = {"countries": ["BR"]}
        avisos.append("A Meta não resolveu as localizações selecionadas. Foi aplicado Brasil como localização.")

    genero_unico = len(form["genero"]) == 1
    local_estrito = any(tipo != "Brasil" for tipo in tipos)
    targeting = {
        "geo_locations": geo,
        "age_min": form["age_min"],
        "age_max": form["age_max"],
        "targeting_automation": {"advantage_audience": int(not (genero_unico or local_estrito))},
    }
    if genero_unico:
        targeting["genders"] = [1 if form["genero"][0] == "Masculino" else 2]
    return targeting


def ler_formulario(campos):
    form_data = {
        "status_publicacao": "ACTIVE" if campos.getlist("status_publicacao") == ["ACTIVE"] else "PAUSED",
        "page_id": campos.get("page_id", DEFAULT_PAGE_ID).strip(),
        "default_page_id": DEFAULT_PAGE_ID,
        "titulo_anuncio": campos.get("titulo_anuncio", "").strip(),
        "texto_principal": campos.get("texto_principal", "").strip(),
        "link_destino": campos.get("link_destino", "").strip(),
        "objetivo": campos.get("objetivo", "").strip(),
        "objetivos": OBJETIVOS,
        "whatsapp_modo": campos.get("whatsapp_modo", "api_oficial").strip(),
        "whatsapp_numero": campos.get("whatsapp_numero", "").strip(),
        "instagram_usuario": campos.get("instagram_usuario", "").strip(),
        "pixel_id": campos.get("pixel_id", "").strip(),
        "sem_pixel": campos.get("sem_pixel") == "1",
        "forcar_trilha": campos.get("forcar_trilha") == "1",
        "evento_conversao": campos.get("evento_conversao", "PURCHASE").strip(),
        "eventos": EVENTOS,
        "cta": campos.get("cta", "SHOP_NOW").strip(),
        "opcoes_cta": OPCOES_CTA,
        "opcoes_publico": OPCOES_PUBLICO,
        "age_min": campos.get("age_min", "").strip() or "18",
        "age_max": campos.get("age_max", "").strip() or "65",
        "campos_localizacao": CAMPOS_LOCALIZACAO,
        "loc_raio_km": campos.get("loc_raio_km", "3").strip(),
        "valor_total": campos.get("valor_total", ""),
        "dias": campos.get("dias", ""),
        "cobranca": campos.get("cobranca", "pre_pago"),
    }

    for campo, opcoes in OPCOES_PUBLICO.items():
        enviados = campos.getlist(campo)
        form_data[campo] = [opcao for opcao in opcoes if opcao in enviados]
    for campo, _ in CAMPOS_LOCALIZACAO.values():
        form_data[campo] = campos.get(campo, "").strip()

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
    mensagem = None
    is_erro = False
    etapas = {}
    form_data = ler_formulario(request.form)
    if request.method == "POST":
        cobranca = form_data["cobranca"]
        status_publicacao = form_data["status_publicacao"]
        forcar_trilha = form_data["forcar_trilha"]
        try:
            for campo in ("age_min", "age_max"):
                idade = form_data[campo].lstrip("0")
                if not re.fullmatch(r"[0-9]{2}", idade) or not 18 <= int(idade) <= 65:
                    raise ValueError("Informe idades inteiras entre 18 e 65 anos.")
                form_data[campo] = int(idade)
            if form_data["age_min"] > form_data["age_max"]:
                raise ValueError("A idade mínima não pode ser maior que a idade máxima.")
            validar_objetivo(form_data)
        except ValueError as erro:
            return render_template_string(
                HTML_TEMPLATE, mensagem=str(erro), is_erro=True, form=form_data,
            )

        try:
            valor_total = float(form_data["valor_total"].replace(",", "."))
            dias = int(form_data["dias"])
            if not math.isfinite(valor_total) or valor_total <= 0 or dias <= 0:
                raise ValueError
            orcamento_diario = round(valor_total / dias, 2)
            centavos_dia = int(round(orcamento_diario * 100))
            if centavos_dia <= 0:
                raise ValueError
            prazo = timedelta(days=dias, minutes=1)
            datetime.now(timezone.utc) + prazo
        except (ValueError, OverflowError):
            return render_template_string(
                HTML_TEMPLATE,
                mensagem="Informe um valor total e um número de dias válidos, com orçamento diário de pelo menos R$ 0,01.",
                is_erro=True,
                form=form_data,
            )

        erros_publico = []
        for campo, rotulo in (
            ("poder_compra", "Poder de Compra"),
            ("genero", "Gênero"),
            ("localizacao_tipos", "Localização"),
        ):
            if not form_data[campo]:
                erros_publico.append(f"Selecione pelo menos uma opção em {rotulo}.")

        locais = []
        if "Brasil" in form_data["localizacao_tipos"]:
            locais.append("Brasil")
        for tipo, (campo, _) in CAMPOS_LOCALIZACAO.items():
            if tipo not in form_data["localizacao_tipos"]:
                continue
            valor = " ".join(form_data[campo].split())
            if not valor:
                erros_publico.append(f"Preencha o campo {tipo}.")
                continue
            local = f"{tipo}: {valor}"
            if tipo == "Bairro":
                try:
                    raio = int(form_data["loc_raio_km"] or "3")
                    if not 1 <= raio <= 80:
                        raise ValueError
                    local += f" ({raio} km)"
                except ValueError:
                    erros_publico.append("Informe um raio inteiro de 1 a 80 km.")
            locais.append(local)

        if erros_publico:
            return render_template_string(
                HTML_TEMPLATE,
                mensagem="\n".join(erros_publico),
                is_erro=True,
                form=form_data,
            )

        rotulo_objetivo, _, objetivo_curto = OBJETIVOS[form_data["objetivo"]]
        trilha = " | ".join((
            objetivo_curto,
            "+".join(form_data["genero"]),
            "/".join(form_data["poder_compra"]),
            " + ".join(locais),
        ))

        account_id = normalizar_account_id(DEFAULT_ACCOUNT_ID)
        token = DEFAULT_TOKEN
        if not re.fullmatch(r"act_[0-9]+", account_id) or not token:
            return render_template_string(
                HTML_TEMPLATE,
                mensagem="Conta de anúncios ou Token não configurados para este cliente.",
                is_erro=True,
                form=form_data,
            )

        etapas = {nome: {"status": "Não executada", "id": ""} for nome in ETAPAS_META}
        arquivo = request.files.get("criativo_arquivo") or request.files.get("criativo_imagem")
        capa = request.files.get("capa_video")
        try:
            extensao = validar_criativo(arquivo, capa, form_data)
        except ValueError as erro:
            return render_template_string(
                HTML_TEMPLATE, mensagem=str(erro), is_erro=True, form=form_data, etapas=etapas,
            )

        # Trava de trilha
        if not forcar_trilha:
            existente = buscar_campanha_por_trilha(account_id, token, trilha)
            if existente:
                return render_template_string(
                    HTML_TEMPLATE,
                    mensagem=(
                        f"Trilha já existente na conta:\n"
                        f"{existente.get('name')} (Status: {existente.get('status')})\n\n"
                        f"Para não misturar públicos, use essa campanha ou marque a caixa "
                        f"'Criar nova campanha mesmo se já existir' e envie novamente."
                    ),
                    is_erro=True,
                    form=form_data,
                )

        page_id = form_data["page_id"] or DEFAULT_PAGE_ID
        if not page_id:
            paginas = consultar_paginas(account_id, token)
            if paginas and len(paginas) == 1:
                page_id = paginas[0]["id"]
            else:
                return render_template_string(
                    HTML_TEMPLATE,
                    mensagem="Selecione uma Página do Facebook ou informe o ID da Página para continuar.",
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

        # Checagem financeira (Pix)
        aviso_saldo = ""
        if cobranca == "pre_pago":
            display_saldo, balance_reais = consultar_status_financeiro(account_id, token)
            if display_saldo:
                aviso_saldo = f"\n[PIX / CONTA] Informação da Meta: {display_saldo}"
            elif balance_reais is not None:
                aviso_saldo = f"\n[PIX / CONTA] Saldo/Fatura retornado pela API: R$ {balance_reais:.2f}"

        inicio = datetime.now()
        nome_camp = f"ADV+ | {trilha} | {dias}d | R${valor_total:.2f} | {inicio:%d/%m}"
        titulo = form_data["titulo_anuncio"]
        avisos = []
        g.execucao_meta = uuid4().hex
        etapa_atual = None
        try:
            objetivo_meta, conjunto, destino = configurar_objetivo(form_data, page_id, token, avisos=avisos)
            publico = montar_targeting(form_data, token, avisos)
            if destino[2]:
                publico["publisher_platforms"] = ["instagram"]

            etapa_atual = "Campanha"
            etapas[etapa_atual]["id"] = criar_objeto_meta(account_id, "campaigns", token, etapa_atual, {
                "name": nome_camp,
                "objective": objetivo_meta,
                "status": status_publicacao,
                "special_ad_categories": [],
                "daily_budget": centavos_dia,
                "bid_strategy": "LOWEST_COST_WITHOUT_CAP",
            })
            etapas[etapa_atual]["status"] = f"Concluída ({status_publicacao})"

            etapa_atual = "Conjunto"
            fim_utc = datetime.now(timezone.utc).replace(microsecond=0) + prazo
            etapas[etapa_atual]["id"] = criar_objeto_meta(account_id, "adsets", token, etapa_atual, {
                "name": f"Conjunto | {titulo}",
                "campaign_id": etapas["Campanha"]["id"],
                "billing_event": "IMPRESSIONS",
                "end_time": fim_utc.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "targeting": publico,
                **conjunto,
                "status": status_publicacao,
            })
            etapas[etapa_atual]["status"] = f"Concluída ({status_publicacao})"

            etapa_atual = "Upload"
            spec = montar_criativo(
                account_id, token, page_id, arquivo, capa, extensao, form_data, destino, etapas[etapa_atual],
            )
            etapas[etapa_atual]["status"] = "Concluída"

            etapa_atual = "Criativo"
            etapas[etapa_atual]["id"] = criar_objeto_meta(account_id, "adcreatives", token, etapa_atual, {
                "name": titulo,
                "object_story_spec": spec,
            })
            etapas[etapa_atual]["status"] = "Concluída"

            etapa_atual = "Anúncio"
            etapas[etapa_atual]["id"] = criar_objeto_meta(account_id, "ads", token, etapa_atual, {
                "name": titulo,
                "adset_id": etapas["Conjunto"]["id"],
                "creative": {"creative_id": etapas["Criativo"]["id"]},
                "status": status_publicacao,
            })
            etapas[etapa_atual]["status"] = f"Concluída ({status_publicacao})"

            formato = "Vídeo" if extensao in FORMATOS_VIDEO else "Imagem"
            mensagem = (
                f"Anúncio criado em {status_publicacao} para {g.nome}!\n"
                f"Objetivo: {rotulo_objetivo}\nNome: {nome_camp}\n"
                f"Criativo: {formato}\nRitmo diário: R$ {orcamento_diario:.2f}/dia\n"
                f"Término do conjunto: {fim_utc.astimezone():%d/%m/%Y às %H:%M}"
            )
        except Exception as erro:
            is_erro = True
            if etapa_atual:
                etapas[etapa_atual]["status"] = "Falhou"
            mensagem = str(erro) if isinstance(erro, ErroMeta) else "Falha interna ao criar a campanha."
            campanha = etapas["Campanha"]
            if campanha["id"] and not etapas["Anúncio"]["id"]:
                try:
                    exclusao = consultar_objeto_meta(
                        requests.delete, campanha["id"], token, "Exclusão da campanha incompleta",
                    )
                    if exclusao.get("success") is not True:
                        raise ErroMeta("A Meta não confirmou a exclusão.")
                except Exception as falha:
                    detalhe = str(falha) if isinstance(falha, ErroMeta) else "Falha interna na exclusão."
                    mensagem += f"\nExclusão automática não confirmada. Verifique a campanha {campanha['id']} na Meta. {detalhe}"
                else:
                    campanha["status"] = "Excluída automaticamente"
                    mensagem += f"\nCampanha incompleta {campanha['id']} excluída automaticamente."
        if avisos:
            mensagem += "\n" + "\n".join(f"Aviso: {aviso}" for aviso in avisos)
        mensagem += aviso_saldo

    return render_template_string(
        HTML_TEMPLATE, mensagem=mensagem, is_erro=is_erro, form=form_data, etapas=etapas,
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
