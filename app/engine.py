"""Leitura dos CSVs (por nome de coluna) e cruzamento PBF x Gestor Escolar."""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from datetime import date

# --------------------------------------------------------------------------
# Normalização
# --------------------------------------------------------------------------


def norm_text(value: str | None) -> str:
    """MAIÚSCULAS, sem acentos, sem pontuação, espaços colapsados."""
    s = unicodedata.normalize("NFD", value or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = re.sub(r"[^A-Za-z0-9]+", " ", s)
    return s.strip().upper()


def norm_header(value: str | None) -> str:
    return norm_text(value).replace(" ", "")


_DATE_RE = re.compile(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})")
_ISO_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


def parse_date(value: str | None) -> str:
    """Devolve a data em ISO (AAAA-MM-DD) para comparar; '' se vazia/ilegível."""
    s = (value or "").strip()
    if not s:
        return ""
    m = _ISO_RE.match(s)
    if m:
        y, mo, d = map(int, m.groups())
    else:
        m = _DATE_RE.match(s)
        if not m:
            return ""
        d, mo, y = map(int, m.groups())
        if y < 100:
            y += 2000 if y <= (date.today().year % 100) else 1900
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return ""


def fmt_date(iso: str, raw: str = "") -> str:
    if iso:
        y, m, d = iso.split("-")
        return f"{d}/{m}/{y}"
    return (raw or "").strip()


# Responsáveis que não identificam ninguém: nunca servem de chave de busca.
_GENERIC_RESP = re.compile(
    r"^(PAI |MAE )?(NAO (DECLARAD[OA]|INFORMAD[OA]|CONSTA)|SEM (INFORMACAO|DECLARACAO)|IGNORAD[OA]|DESCONHECID[OA])\b"
)


def resp_key(value: str | None) -> str:
    k = norm_text(value)
    if not k or _GENERIC_RESP.match(k):
        return ""
    return k


def cpf_key(value: str | None) -> str:
    """CPF só com dígitos (11), com dígitos verificadores válidos; '' caso contrário.
    Zeros à esquerda perdidos pelo Excel são repostos. CPFs como 000.000.000-00 são descartados."""
    d = re.sub(r"\D", "", value or "")
    if not 9 <= len(d) <= 11:
        return ""
    d = d.zfill(11)
    if d == d[0] * 11:
        return ""
    for n in (9, 10):
        soma = sum(int(d[i]) * (n + 1 - i) for i in range(n))
        dv = (soma * 10) % 11 % 10
        if dv != int(d[n]):
            return ""
    return d


def fmt_cpf(value: str | None) -> str:
    """Formata como 000.000.000-00 quando válido; senão devolve o texto original."""
    k = cpf_key(value)
    return f"{k[:3]}.{k[3:6]}.{k[6:9]}-{k[9:]}" if k else (value or "").strip()


# --------------------------------------------------------------------------
# Leitura por nome de coluna
# --------------------------------------------------------------------------

# chave interna -> nomes aceitos (já normalizados por norm_header)
PBF_COLS = {
    "nis": {"NIS", "NISALUNO", "NISDOALUNO"},
    "nome": {"NOMEDOALUNO", "ALUNO", "ALUNOS", "NOME", "ESTUDANTE", "NOMEDOESTUDANTE"},
    "nasc": {"DATADENASCIMENTO", "DATANASCIMENTO", "DTNASCIMENTO", "NASCIMENTO", "DATANASC"},
    "resp": {"NOMEDORESPONSAVEL", "RESPONSAVEL", "NOMERESPONSAVEL"},
    "situacao": {"SITUACAO"},
    "uf": {"UF"},
    "municipio": {"MUNICIPIO"},
    "cpf": {"CPF"},
    "nis_resp": {"NISRESPONSAVEL", "NISDORESPONSAVEL"},
    "inep": {"INEP", "INEPESCOLA", "CODIGOINEP"},
    "escola": {"ESCOLA", "NOMEDAESCOLA"},
    "dependencia": {"DEPENDENCIA"},
    "serie": {"SERIEDOESTUDANTE", "SERIE"},
}
PBF_REQUIRED = ["nis", "nome", "nasc", "resp"]

GE_COLS = {
    "nome": {"ALUNOS", "ALUNO", "NOMEDOALUNO", "NOME", "ESTUDANTE"},
    "nasc": {"DATADENASCIMENTO", "DATANASCIMENTO", "DTNASCIMENTO", "NASCIMENTO", "DATANASC"},
    "f1": {"FILIACAO1", "FILIACAO01", "FILIACAOUM"},
    "f2": {"FILIACAO2", "FILIACAO02", "FILIACAODOIS"},
    "turma": {"TURMA"},
    "inep": {"INEPESCOLA", "INEP", "CODIGOINEP"},
    "escola": {"ESCOLA", "NOMEDAESCOLA"},
    "cpf": {"CPF", "CPFALUNO", "CPFDOALUNO"},
    "situacao": {"SITUACAODAMATRICULA", "SITUACAOMATRICULA", "SITUACAO"},
}
GE_REQUIRED = ["nome", "nasc", "f1"]

LABELS = {
    "nis": "NIS",
    "nome": "Nome do Aluno",
    "nasc": "Data de Nascimento",
    "resp": "Nome do Responsável",
    "situacao": "Situação",
    "f1": "FILIAÇÃO1",
    "f2": "FILIAÇÃO2",
    "turma": "TURMA",
    "inep": "INEP ESCOLA",
    "escola": "ESCOLA",
    "cpf": "CPF",
}


class ArquivoInvalido(ValueError):
    """Erro de leitura do arquivo. `detalhe` leva informações técnicas (sem dados de alunos)."""

    def __init__(self, msg: str, detalhe: dict | None = None):
        super().__init__(msg)
        self.detalhe = detalhe or {}


@dataclass
class Arquivo:
    tipo: str  # "pbf" | "ge"
    nome: str
    rows: list[dict]
    mapa: dict[str, int]
    avisos: list[str]
    lidos: int = 0
    extra: dict = field(default_factory=dict)
    ordem: list[dict] | None = None  # ordem original do arquivo (GE)


def decode_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _map_header(row: list[str], spec: dict[str, set[str]]) -> dict[str, int]:
    found: dict[str, int] = {}
    for i, cell in enumerate(row):
        h = norm_header(cell)
        if not h:
            continue
        for key, names in spec.items():
            if h in names and key not in found:
                found[key] = i
    return found


def _linhas_txt(linhas: list[int], limite: int = 8) -> str:
    if len(linhas) <= limite:
        return ", ".join(map(str, linhas))
    return ", ".join(map(str, linhas[:limite])) + f" e mais {len(linhas) - limite}"


def _cols_txt(cells: list[str], limite: int = 14) -> str:
    c = [x.strip() for x in cells if x.strip()]
    return ", ".join(f"“{x}”" for x in c[:limite]) + (" …" if len(c) > limite else "")


def read_table(raw: bytes, spec: dict[str, set[str]], required: list[str], nome: str):
    """Acha a linha de cabeçalho (ignora títulos do relatório) e devolve
    (linhas como dict com '_linha', mapa de colunas, preâmbulo, nº da linha do cabeçalho)."""
    if raw[:2] == b"PK" or raw[:4] == b"\xd0\xcf\x11\xe0":
        raise ArquivoInvalido(
            f"O arquivo '{nome}' parece ser uma planilha do Excel, não um .csv. Salve/exporte como CSV e envie novamente.",
            {"arquivo": nome, "motivo": "formato_excel"})
    text = decode_bytes(raw)
    if not text.strip():
        raise ArquivoInvalido(f"O arquivo '{nome}' está vazio.", {"arquivo": nome, "motivo": "vazio"})
    melhor = None  # (qtde faltando, linha, faltando, células)
    for delim in (";", ",", "\t", "|"):
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
        for hi, row in enumerate(rows[:60]):
            mapping = _map_header(row, spec)
            missing = [k for k in required if k not in mapping]
            if not missing:
                data = []
                for n, r in enumerate(rows[hi + 1:], start=hi + 2):
                    if not any((c or "").strip() for c in r):
                        continue
                    d = {k: (r[i].strip() if i < len(r) else "") for k, i in mapping.items()}
                    d["_linha"] = n
                    data.append(d)
                pre = "\n".join(" ".join(r) for r in rows[:hi])
                return data, mapping, pre, hi + 1
            if len(mapping) >= 2 and (melhor is None or len(missing) < melhor[0]):
                melhor = (len(missing), hi + 1, missing, row)
    if melhor:
        _, linha, faltando, cells = melhor
        nomes = ", ".join(f"“{LABELS.get(k, k)}”" for k in faltando)
        raise ArquivoInvalido(
            f"Arquivo '{nome}', cabeçalho na linha {linha}: não encontrei a(s) coluna(s) {nomes}. "
            f"Colunas encontradas: {_cols_txt(cells)}. Confira se enviou o arquivo certo ou baixe o modelo .csv.",
            {"arquivo": nome, "linha_cabecalho": linha, "faltando": [LABELS.get(k, k) for k in faltando],
             "encontradas": [c.strip() for c in cells if c.strip()][:40]})
    primeira = next(csv.reader(io.StringIO(text), delimiter=";"), [])
    raise ArquivoInvalido(
        f"Não consegui identificar o cabeçalho do arquivo '{nome}' (linha 1: {_cols_txt(primeira) or 'em branco'}). "
        "Confira se é um .csv e baixe o modelo para comparar.",
        {"arquivo": nome, "motivo": "sem_cabecalho"})


# --------------------------------------------------------------------------
# Leitura de cada arquivo
# --------------------------------------------------------------------------

def _sort_key(r: dict):
    return (norm_text(r.get("nome")), r.get("nasc_iso") or "", r.get("nis", ""))


MAX_LINHAS_AVISO = 500  # limite de linhas identificadas por aviso (o texto continua citando o total)


class Aviso(str):
    """Texto do aviso + identificação das linhas citadas (para o usuário achar o aluno no arquivo).
    Por ser `str`, continua funcionando onde se espera texto."""
    linhas: list[dict]
    total: int

    def __new__(cls, texto: str, linhas: list[dict] | None = None):
        obj = super().__new__(cls, texto)
        obj.total = len(linhas or [])
        obj.linhas = (linhas or [])[:MAX_LINHAS_AVISO]
        return obj

    def para_json(self) -> dict:
        return {"texto": str(self), "linhas": self.linhas, "total": self.total}


def _ident(r: dict, campo: str = "", valor: str = "") -> dict:
    """Dados principais da linha para identificar o aluno (valores como estão no arquivo)."""
    return {"linha": r.get("_linha"), "nome": r.get("nome", ""), "nasc": r.get("nasc", ""),
            "nis": r.get("nis", ""), "turma": r.get("turma", ""), "escola": r.get("escola", ""),
            "campo": campo, "valor": valor}


def _prepara_datas(data: list[dict], avisos: list[str], rotulo: str):
    sem_nome, data_inv, rows = [], [], []
    for r in data:
        if not r.get("nome"):
            sem_nome.append(_ident(r, "Nome do aluno", "(vazio)"))
            continue
        iso = parse_date(r.get("nasc"))
        if not iso:
            data_inv.append(_ident(r, "Data de nascimento", r.get("nasc") or "(vazia)"))
        r["nasc_iso"] = iso
        r["nasc"] = fmt_date(iso, r.get("nasc", ""))
        rows.append(r)
    if sem_nome:
        avisos.append(Aviso(f"Linha(s) {_linhas_txt([x['linha'] for x in sem_nome])}: sem nome do aluno — ignorada(s).",
                            sem_nome))
    if data_inv:
        avisos.append(Aviso(
            f"Linha(s) {_linhas_txt([x['linha'] for x in data_inv])}: data de nascimento vazia ou inválida — "
            "esses alunos só podem ser localizados por regras que não usam a data.", data_inv))
    return rows


def _prepara_cpf(rows: list[dict], avisos: list[str]) -> None:
    """Guarda o CPF normalizado em 'cpf_k' (chave de busca) e o formatado em 'cpf' (exibição)."""
    invalidos = []
    for r in rows:
        bruto = r.get("cpf", "")
        r["cpf_k"] = cpf_key(bruto)
        if bruto and not r["cpf_k"] and re.sub(r"[0\D]", "", bruto):
            invalidos.append(_ident(r, "CPF", bruto))
        r["cpf"] = fmt_cpf(bruto)
    if invalidos:
        avisos.append(Aviso(f"Linha(s) {_linhas_txt([x['linha'] for x in invalidos])}: CPF inválido — "
                            "não será usado na busca por CPF.", invalidos))


def parse_pbf(raw: bytes, nome: str = "PBF.csv") -> Arquivo:
    data, mapa, pre, hl = read_table(raw, PBF_COLS, PBF_REQUIRED, nome)
    avisos: list[str] = []
    m = re.search(r"emitido em (\d{2}/\d{2}/\d{4})(?:\s+(?:às|as)\s+(\d{1,2}:\d{2}))?", pre, re.I)
    emitido = (m.group(1) + (f" {m.group(2)}" if m.group(2) else "")) if m else ""
    manter, ign = [], []
    for r in data:
        if "situacao" in mapa and r.get("situacao") and r.get("nome"):
            s = norm_text(r["situacao"])
            if not (s.startswith("NLOC") or "NAO LOCALIZAD" in s):
                ign.append(_ident(r, "Situação", r.get("situacao", "")))
                continue
        manter.append(r)
    if ign:
        avisos.append(Aviso(f"{len(ign)} linha(s) (ex.: {_linhas_txt([x['linha'] for x in ign], 3)}) ignorada(s): "
                            "situação diferente de “NLOC - Aluno não localizado”.", ign))
    rows = _prepara_datas(manter, avisos, "PBF")
    _prepara_cpf(rows, avisos)
    if not rows:
        raise ArquivoInvalido(
            f"Nenhum aluno não localizado (situação NLOC) encontrado no arquivo '{nome}'.",
            {"arquivo": nome, "motivo": "sem_registros", "linha_cabecalho": hl})
    rows.sort(key=_sort_key)
    return Arquivo("pbf", nome, rows, mapa, avisos, lidos=len(data), extra={
        "emitido_em": emitido,
        "uf": next((r.get("uf") for r in rows if r.get("uf")), ""),
        "municipio": next((r.get("municipio") for r in rows if r.get("municipio")), ""),
    })


def parse_ge(raw: bytes, nome: str = "GE.csv") -> Arquivo:
    data, mapa, _, hl = read_table(raw, GE_COLS, GE_REQUIRED, nome)
    avisos: list[str] = []
    for k in ("f2", "turma", "inep", "escola"):
        if k not in mapa:
            avisos.append(f"Coluna “{LABELS[k]}” não encontrada — ficará em branco.")
    if "cpf" not in mapa:
        avisos.append("Coluna “CPF” não encontrada — a busca por CPF não será usada.")
    if "situacao" in mapa:
        # O relatório deve trazer só matrículas ativas; outras situações são descartadas com aviso.
        ativos, inativos = [], defaultdict(list)
        for r in data:
            s = (r.get("situacao") or "").strip()
            if s and not norm_text(s).startswith("ATIV"):
                inativos[s].append(_ident(r, "Situação da matrícula", s))
            else:
                ativos.append(r)
        for s, linhas in inativos.items():
            avisos.append(Aviso(f"{len(linhas)} linha(s) com situação “{s}” (ex.: {_linhas_txt([x['linha'] for x in linhas], 3)}) "
                                "ignorada(s): só matrículas ativas são consideradas.", linhas))
        data = ativos
    rows = _prepara_datas(data, avisos, "GE")
    for r in rows:
        for k in ("f2", "turma", "inep", "escola", "cpf"):
            r.setdefault(k, "")
    _prepara_cpf(rows, avisos)
    if not rows:
        raise ArquivoInvalido(f"Nenhuma matrícula encontrada no arquivo '{nome}'.",
                              {"arquivo": nome, "motivo": "sem_registros", "linha_cabecalho": hl})
    return Arquivo("ge", nome, sorted(rows, key=_sort_key), mapa, avisos, lidos=len(data), ordem=rows)


# --------------------------------------------------------------------------
# Cruzamento
# --------------------------------------------------------------------------

# Ordem de prioridade: é o código exibido quando mais de uma regra coincide.
REGRAS = ["CPF", "NF1", "NF2", "ND", "F1D", "F2D"]
REGRAS_DESC = {
    "CPF": "CPF do aluno igual nos dois arquivos",
    "NF1": "Nome do aluno e nome do responsável com a Filiação 1",
    "NF2": "Nome do aluno e nome do responsável com a Filiação 2",
    "ND": "Nome do aluno e data de nascimento",
    "F1D": "Data de nascimento e nome do responsável com a Filiação 1",
    "F2D": "Data de nascimento e nome do responsável com a Filiação 2",
}
# Versão curta, usada nas dicas (tooltip) e na legenda.
REGRAS_CURTA = {
    "CPF": "CPF do aluno",
    "NF1": "Nome + Filiação 1",
    "NF2": "Nome + Filiação 2",
    "ND": "Nome + Data de nascimento",
    "F1D": "Filiação 1 + Data de nascimento",
    "F2D": "Filiação 2 + Data de nascimento",
}


@dataclass
class Resultado:
    pbf: list[dict]
    ge: list[dict]
    localizados: list[dict]
    nao_localizados: list[dict]
    possiveis: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    avisos: list[str] = field(default_factory=list)


def cruzar(pbf_arq: Arquivo, ge_arq: Arquivo, mes_ref: str = "") -> Resultado:
    pbf, ge = pbf_arq.rows, ge_arq.ordem or ge_arq.rows
    idx: dict[tuple, list[int]] = defaultdict(list)
    for i, g in enumerate(ge):
        nm = norm_text(g["nome"])
        d = g["nasc_iso"]
        f1, f2 = resp_key(g.get("f1")), resp_key(g.get("f2"))
        if g.get("cpf_k"):
            idx["CPF", g["cpf_k"]].append(i)
        if nm and d:
            idx["ND", nm, d].append(i)
        if nm and f1:
            idx["NF1", nm, f1].append(i)
        if nm and f2:
            idx["NF2", nm, f2].append(i)
        if d and f1:
            idx["F1D", d, f1].append(i)
        if d and f2:
            idx["F2D", d, f2].append(i)

    localizados: list[dict] = []
    nao: list[dict] = []
    for p in pbf:
        nm, d, rs = norm_text(p["nome"]), p["nasc_iso"], resp_key(p.get("resp"))
        cpf = p.get("cpf_k", "")
        chaves = {
            "CPF": (cpf,) if cpf else None,
            "NF1": (nm, rs) if nm and rs else None,
            "NF2": (nm, rs) if nm and rs else None,
            "ND": (nm, d) if nm and d else None,
            "F1D": (d, rs) if d and rs else None,
            "F2D": (d, rs) if d and rs else None,
        }
        achados: list[tuple[str, int]] = []
        for regra in REGRAS:
            ch = chaves[regra]
            if ch:
                achados += [(regra, i) for i in idx.get((regra,) + ch, [])]
        if not achados:
            nao.append(p)
            continue
        regra, gi = min(achados, key=lambda t: (REGRAS.index(t[0]), t[1]))
        g = ge[gi]
        outras_idx = sorted({i for _, i in achados if i != gi})
        loc = dict(p)
        loc.update({
            "f1": g.get("f1", ""), "f2": g.get("f2", ""), "turma": g.get("turma", ""),
            "inep_ge": g.get("inep", ""), "escola_ge": g.get("escola", ""), "busca": regra,
            "outras": [{
                "turma": ge[i].get("turma", ""), "escola": ge[i].get("escola", ""),
                "busca": min((t[0] for t in achados if t[1] == i), key=REGRAS.index),
            } for i in outras_idx],
        })
        localizados.append(loc)

    localizados.sort(key=_sort_key)
    nao.sort(key=_sort_key)
    possiveis = semelhantes(nao, ge)
    meta = {
        "mes_ref": mes_ref,
        "emitido_em": pbf_arq.extra.get("emitido_em", ""),
        "uf": pbf_arq.extra.get("uf", ""),
        "municipio": pbf_arq.extra.get("municipio", ""),
        "arquivo_pbf": pbf_arq.nome, "arquivo_ge": ge_arq.nome,
        "por_regra": {r: sum(1 for x in localizados if x["busca"] == r) for r in REGRAS},
        "com_varias_matriculas": sum(1 for x in localizados if x["outras"]),
    }
    return Resultado(pbf=pbf, ge=ge_arq.rows, localizados=localizados, nao_localizados=nao,
                     possiveis=possiveis, meta=meta, avisos=pbf_arq.avisos + ge_arq.avisos)


# --------------------------------------------------------------------------
# Possíveis localizados (dados parecidos, mas não idênticos)
# --------------------------------------------------------------------------
#
# Para quem não foi achado pelas regras exatas, procura no GE um registro com
# pelo menos DOIS destes três critérios "próximos":
#   - nome do aluno parecido (grafia diferente, sobrenome a mais/a menos);
#   - nome do responsável parecido com a Filiação 1 ou 2;
#   - data de nascimento igual ou quase (dia/mês invertidos ou só uma parte diferente).
# Se o nome do aluno NÃO for parecido, exige responsável parecido + data igual/invertida
# (evita sugerir um irmão, que tem a mesma mãe e data parecida).
# Não altera a lista de não localizados: é uma sugestão para conferência manual.

LIMIAR_NOME = 0.85     # semelhança mínima para considerar dois nomes "parecidos"
LIMIAR_SCORE = 0.60    # nota mínima do conjunto (corta casos fracos que passaram no filtro acima)
_PARTICULAS = {"DA", "DE", "DO", "DAS", "DOS", "E"}


def _tokens(nome_norm: str) -> list[str]:
    return [t for t in nome_norm.split() if t not in _PARTICULAS]


def sim_nome(a: str, b: str) -> float:
    """Semelhança (0 a 1) entre dois nomes já normalizados."""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    ja, jb = " ".join(ta), " ".join(tb)
    if ja == jb or "".join(ta) == "".join(tb):  # só partículas ou espaços diferentes
        return 0.98
    r = max(SequenceMatcher(None, ja, jb).ratio(),
            SequenceMatcher(None, " ".join(sorted(ta)), " ".join(sorted(tb))).ratio())
    # um nome contido no outro (ex.: falta um sobrenome), mesmo primeiro nome
    curto, longo = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if len(curto) >= 2 and curto[0] == longo[0] and set(curto) <= set(longo):
        r = max(r, 0.9)
    # primeiro nome bem diferente (ex.: irmãos com os mesmos sobrenomes) não conta como "parecido"
    elif SequenceMatcher(None, ta[0], tb[0]).ratio() < 0.75:
        r = min(r, 0.8)
    return r


def sim_data(a: str, b: str) -> tuple[float, str]:
    """(nota, descrição) para duas datas ISO."""
    if not a or not b:
        return 0.0, ""
    if a == b:
        return 1.0, "mesma data de nascimento"
    ya, ma, da = a.split("-")
    yb, mb, db = b.split("-")
    if ya == yb and ma == db and da == mb:
        return 0.8, "data com dia e mês invertidos"
    if (ya == yb) + (ma == mb) + (da == db) == 2:
        return 0.6, "data quase igual"
    return 0.0, ""


def _bloco_nome(nome_norm: str) -> str:
    t = _tokens(nome_norm)
    return f"{t[0]} {t[-1]}" if len(t) >= 2 else ""


def semelhantes(nao: list[dict], ge: list[dict]) -> list[dict]:
    """Sugere, para cada não localizado, o registro do GE mais parecido (se houver)."""
    # Índices de bloqueio: só comparamos pares que compartilham a data, o primeiro+último
    # nome do aluno ou o primeiro+último nome do responsável/filiação.
    blocos: dict[tuple, list[int]] = defaultdict(list)
    prep = []
    for i, g in enumerate(ge):
        nm = norm_text(g["nome"])
        f1, f2 = resp_key(g.get("f1")), resp_key(g.get("f2"))
        prep.append((nm, f1, f2))
        if g["nasc_iso"]:
            blocos["D", g["nasc_iso"]].append(i)
        if k := _bloco_nome(nm):
            blocos["N", k].append(i)
        for f in {f1, f2}:
            if f and (k := _bloco_nome(f)):
                blocos["R", k].append(i)

    out: list[dict] = []
    for p in nao:
        nm, rs, d = norm_text(p["nome"]), resp_key(p.get("resp")), p["nasc_iso"]
        cand: set[int] = set()
        if d:
            cand.update(blocos.get(("D", d), []))
            y, m, dd = d.split("-")
            cand.update(blocos.get(("D", f"{y}-{dd}-{m}"), []))
        if k := _bloco_nome(nm):
            cand.update(blocos.get(("N", k), []))
        if rs and (k := _bloco_nome(rs)):
            cand.update(blocos.get(("R", k), []))

        melhores: list[tuple] = []
        for i in cand:
            g = ge[i]
            gnm, f1, f2 = prep[i]
            sn = sim_nome(nm, gnm)
            s1, s2 = sim_nome(rs, f1), sim_nome(rs, f2)
            sr, fil = (s1, "Filiação 1") if s1 >= s2 else (s2, "Filiação 2")
            sd, desc_d = sim_data(d, g["nasc_iso"])
            nome_ok, resp_ok = sn >= LIMIAR_NOME, sr >= LIMIAR_NOME
            if nome_ok:
                if not (resp_ok or sd > 0):
                    continue
            # Nome diferente: só aceita responsável parecido + data igual (ou dia/mês invertidos).
            # "Data quase igual" com o mesmo responsável costuma ser irmão, não o mesmo aluno.
            elif not (resp_ok and sd >= 0.8):
                continue
            if rs and (f1 or f2):
                score = 0.45 * sn + 0.35 * sr + 0.20 * sd
            else:  # responsável genérico/vazio: só nome e data contam
                score = 0.70 * sn + 0.30 * sd
            if score < LIMIAR_SCORE:
                continue
            motivo = []
            if sn >= LIMIAR_NOME:
                motivo.append("mesmo nome" if sn == 1 else "nome parecido")
            if sr >= LIMIAR_NOME:
                motivo.append(f"responsável {'igual à' if sr == 1 else 'parecido com a'} {fil}")
            if desc_d:
                motivo.append(desc_d)
            melhores.append((-score, i, motivo))
        if not melhores:
            continue
        melhores.sort(key=lambda t: (t[0], t[1]))
        neg, gi, motivo = melhores[0]
        g = ge[gi]
        item = {k: p.get(k, "") for k in ("nis", "nome", "nasc", "nasc_iso", "resp", "cpf")}
        item.update({
            "nome_ge": g["nome"], "nasc_ge": g["nasc"], "nasc_ge_iso": g["nasc_iso"], "f1": g.get("f1", ""), "f2": g.get("f2", ""),
            "turma": g.get("turma", ""), "inep_ge": g.get("inep", ""), "escola_ge": g.get("escola", ""),
            "semelhanca": f"{round(-neg * 100)}%",
            "motivo": (lambda t: t[:1].upper() + t[1:])("; ".join(motivo)),
            "outras": [{"nome": ge[i]["nome"], "turma": ge[i].get("turma", ""), "escola": ge[i].get("escola", ""),
                        "semelhanca": f"{round(-s * 100)}%"} for s, i, _ in melhores[1:6]],
        })
        out.append(item)
    out.sort(key=_sort_key)
    return out


def processar(pbf_bytes: bytes, ge_bytes: bytes, pbf_nome="PBF.csv", ge_nome="GE.csv", mes_ref="") -> Resultado:
    return cruzar(parse_pbf(pbf_bytes, pbf_nome), parse_ge(ge_bytes, ge_nome), mes_ref)
