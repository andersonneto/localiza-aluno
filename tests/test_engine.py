import random, sys, csv, io
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from app.engine import processar, ArquivoInvalido
import pytest

PBF = ("x;;;\n;;;\nAno;UF;Município;NIS;Nome do Aluno;Data de Nascimento;Nome do Responsável;Situação\n"
       "2026;PA;X;1;JOÃO  DA SILVA;01/02/2015;MARIA SOUZA;NLOC - Aluno não localizado\n"
       "2026;PA;X;2;ANA LIMA;03/04/2016;PAI NAO DECLARADO;NLOC - Aluno não localizado\n"
       "2026;PA;X;3;ZZ;03/04/2010;ZZ;NLOC - Aluno não localizado\n")
GE = ("EXTRA,ESCOLA,TURMA,FILIAÇÃO2,FILIAÇÃO1,DATA DE NASCIMENTO,ALUNOS,INEP ESCOLA\n"
      "q,ESC A,1º A,,MARIA SOUZA,15/08/2015,JOAO DA SILVA,111\n"
      "q,ESC B,2º B,PAI NAO DECLARADO,,03/04/2016,ANA LIMA,222\n")

def test_colunas_fora_de_ordem_e_regras():
    r = processar(PBF.encode(), GE.encode())
    assert [x["nis"] for x in r.localizados] == ["2", "1"]
    assert r.localizados[1]["busca"] == "NF1" and r.localizados[1]["escola_ge"] == "ESC A"
    assert r.localizados[0]["busca"] == "ND"  # "PAI NAO DECLARADO" não vale como responsável
    assert [x["nis"] for x in r.nao_localizados] == ["3"]

def test_coluna_obrigatoria_ausente():
    with pytest.raises(ArquivoInvalido):
        processar(PBF.encode(), b"ALUNOS,TURMA\nA,B\n")

def test_dados_reais_se_existirem():
    p, g = Path("samples/pbf.csv"), Path("samples/ge.csv")
    if not (p.exists() and g.exists()): pytest.skip()
    r = processar(p.read_bytes(), g.read_bytes())
    assert (len(r.localizados), len(r.nao_localizados)) == (36, 626)


def test_avisos_com_numero_da_linha():
    from app.engine import parse_ge
    a = parse_ge("ALUNOS,DATA DE NASCIMENTO,FILIAÇÃO1\nANA,31/02/2015,M\n,01/01/2015,X\nBIA,,Y\n".encode())
    txt = " ".join(a.avisos)
    assert "Linha(s) 3" in txt and "Linha(s) 2, 4" in txt

def test_erro_traz_colunas_encontradas():
    with pytest.raises(ArquivoInvalido) as e:
        processar(PBF.encode(), b"ALUNOS,DATA DE NASCIMENTO\nA,01/01/2010\n")
    assert "FILIAÇÃO1" in str(e.value) and e.value.detalhe["linha_cabecalho"] == 1


# ---------------------------------------------------------------- CPF
def _cpf(base9: str) -> str:
    """Gera um CPF fictício válido a partir de 9 dígitos."""
    d = base9
    for n in (9, 10):
        soma = sum(int(d[i]) * (n + 1 - i) for i in range(n))
        d += str((soma * 10) % 11 % 10)
    return d


def test_cpf_key():
    from app.engine import cpf_key, fmt_cpf
    c = _cpf("012345678")
    assert cpf_key(c) == c
    assert cpf_key(c.lstrip("0")) == c                      # zero à esquerda perdido no Excel
    assert cpf_key(fmt_cpf(c)) == c and fmt_cpf(c).count(".") == 2
    assert cpf_key("00000000000") == "" and cpf_key("12345678900") == "" and cpf_key("") == ""


def test_regra_cpf_tem_prioridade():
    c = _cpf("123456789")
    pbf = ("CPF;NIS;Nome do Aluno;Data de Nascimento;Nome do Responsável\n"
           f"{c};9;NOME TOTALMENTE DIFERENTE;01/01/2001;FULANA\n"
           f"{c[:3]}.{c[3:6]}.{c[6:9]}-{c[9:]};8;BIA;02/02/2012;MAE BIA\n")
    ge = ("ALUNOS,DATA DE NASCIMENTO,FILIAÇÃO1,CPF,TURMA\n"
          f"BEATRIZ SOUZA,05/05/2015,OUTRA,{c},3º A\n"
          "BIA,02/02/2012,MAE BIA,,1º A\n")
    r = processar(pbf.encode(), ge.encode())
    por_nis = {x["nis"]: x for x in r.localizados}
    assert por_nis["9"]["busca"] == "CPF" and por_nis["9"]["turma"] == "3º A"
    assert por_nis["8"]["busca"] == "CPF" and len(por_nis["8"]["outras"]) == 1  # NF1 vira "outra" matrícula
    assert r.meta["por_regra"]["CPF"] == 2


def test_ge_ignora_matricula_nao_ativa():
    from app.engine import parse_ge
    a = parse_ge("ALUNOS,DATA DE NASCIMENTO,FILIAÇÃO1,SITUAÇÃO DA MATRÍCULA\n"
                 "ANA,01/01/2015,M,Ativo\nBIA,01/01/2015,M,Transferido\nCAU,01/01/2015,M,\n".encode())
    assert sorted(r["nome"] for r in a.rows) == ["ANA", "CAU"]
    assert any("Transferido" in x and "3" in x for x in a.avisos)


# ---------------------------------------------------------------- possíveis localizados
def test_possiveis_localizados():
    pbf = ("NIS;Nome do Aluno;Data de Nascimento;Nome do Responsável\n"
           "1;GUILERME DA SILVA ARAUJO;12/04/2013;DAIANE KELLY MARIA DA SILVA\n"   # nome com erro + mesma data
           "2;PEDRO ALVES COSTA;05/03/2014;JOANA ALVES COSTA\n"                     # dia/mês invertidos
           "3;FULANO SEM PAR;01/01/2010;CICLANA QUALQUER\n")
    ge = ("ALUNOS,DATA DE NASCIMENTO,FILIAÇÃO1,FILIAÇÃO2,TURMA,ESCOLA\n"
          "GUILHERME DA SILVA ARAUJO,12/04/2013,DAIANE KELLY M DA SILVA,,6º B,ESC A\n"
          "PEDRO ALVES DA COSTA,03/05/2014,,JOANA ALVES COSTA,7º A,ESC B\n"
          "OUTRO ALUNO,01/01/2010,OUTRA MAE,,1º A,ESC C\n")
    r = processar(pbf.encode(), ge.encode())
    assert not r.localizados and len(r.nao_localizados) == 3
    pos = {x["nis"]: x for x in r.possiveis}
    assert set(pos) == {"1", "2"}
    assert pos["1"]["nome_ge"] == "GUILHERME DA SILVA ARAUJO" and pos["1"]["escola_ge"] == "ESC A"
    assert "invertidos" in pos["2"]["motivo"] and "Filiação 2" in pos["2"]["motivo"]


# ---------------------------------------------------------------- ordenação das tabelas
def test_ordenacao_das_abas():
    from app.main import _ordenar
    rows = [{"nome": "BIA", "nasc": "05/01/2015", "nasc_iso": "2015-01-05", "nis": "100", "busca": "ND"},
            {"nome": "ÁLVARO", "nasc": "", "nasc_iso": "", "nis": "20", "busca": "CPF"},
            {"nome": "CAIO", "nasc": "01/12/2010", "nasc_iso": "2010-12-01", "nis": "3", "busca": "NF1"}]
    nomes = lambda rs: [r["nome"] for r in rs]
    assert nomes(_ordenar("localizados", rows, "nome", "asc")[0]) == ["ÁLVARO", "BIA", "CAIO"]   # sem acento
    assert nomes(_ordenar("localizados", rows, "nasc", "asc")[0]) == ["CAIO", "BIA", "ÁLVARO"]   # data real, vazio no fim
    assert nomes(_ordenar("localizados", rows, "nasc", "desc")[0]) == ["BIA", "CAIO", "ÁLVARO"]  # vazio no fim também
    assert nomes(_ordenar("localizados", rows, "nis", "asc")[0]) == ["CAIO", "ÁLVARO", "BIA"]    # número, não texto
    assert nomes(_ordenar("localizados", rows, "busca", "asc")[0]) == ["ÁLVARO", "CAIO", "BIA"]  # prioridade da regra
    assert _ordenar("localizados", rows, "coluna_invalida", "asc")[1] == ""                       # ignora coluna desconhecida
    pos = [{"semelhanca": "85%"}, {"semelhanca": "100%"}, {"semelhanca": "9%"}]
    r, col, d = _ordenar("possiveis", pos)                                                          # padrão: semelhança ↓
    assert (col, d) == ("semelhanca", "desc") and [x["semelhanca"] for x in r] == ["100%", "85%", "9%"]


def test_avisos_identificam_o_aluno():
    from app.engine import parse_ge, Aviso
    a = parse_ge(("ALUNOS,DATA DE NASCIMENTO,FILIAÇÃO1,TURMA,ESCOLA,CPF\n"
                  "ANA,01/01/2015,M,1º A,ESC A,12345678900\n"
                  "BIA,31/02/2015,M,2º A,ESC B,\n").encode())
    cpf = next(x for x in a.avisos if "CPF inválido" in x)
    assert isinstance(cpf, Aviso) and cpf.total == 1
    esperado = {"linha": 2, "nome": "ANA", "nasc": "01/01/2015", "turma": "1º A", "campo": "CPF", "valor": "12345678900"}
    assert esperado.items() <= cpf.linhas[0].items()
    data = next(x for x in a.avisos if "data de nascimento" in x)
    assert data.linhas[0]["nome"] == "BIA" and data.linhas[0]["valor"] == "31/02/2015"
    assert cpf.para_json()["texto"] == str(cpf)
