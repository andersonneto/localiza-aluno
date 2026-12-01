(() => {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const store = {
    get(k) { try { return sessionStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { sessionStorage.setItem(k, v); } catch {} },
    del(k) { try { sessionStorage.removeItem(k); } catch {} },
  };
  const S = { sid: store.get("sid"), abas: null, regras: null, tab: "dados", est: null,
              list: { page: 1, q: "", per: 50, ordem: "", dir: "" } };
  const NOMES = { pbf: "Sistema Presença", ge: "Gestor Escolar" };

  const fmtN = n => Number(n).toLocaleString("pt-BR");
  const fmtSize = b => b > 1048576 ? (b / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(b / 1024)) + " KB";
  const el = (tag, props = {}, ...kids) => {
    const e = Object.assign(document.createElement(tag), props);
    kids.flat().forEach(k => e.append(k));
    return e;
  };

  // ------------------------------------------------------------ toasts
  function toast(tipo, titulo, texto, ms) {
    const t = el("div", { className: "toast " + (tipo === "ok" ? "" : tipo), role: tipo === "err" ? "alert" : "status" },
      el("div", {}, el("b", { textContent: titulo }), texto ? el("span", { textContent: texto }) : ""),
      el("button", { type: "button", ariaLabel: "Fechar", textContent: "✕", onclick: () => t.remove() }));
    $("#toasts").append(t);
    setTimeout(() => t.remove(), ms ?? (tipo === "err" ? 14000 : 6000));
  }

  // ------------------------------------------------------------ versão
  // O servidor já grava a versão no HTML; só consulta a API se a página veio sem ela.
  if (/__|…|^$/.test($("#versao").textContent.trim())) {
    fetch("/api/saude").then(r => r.json()).then(j => { $("#versao").textContent = j.versao; }).catch(() => {});
  }

  // ------------------------------------------------------------ dicas (tooltip) em qualquer [data-tip]
  const tip = $("#tip");
  let tipAlvo = null;
  function mostraTip(alvo) {
    const txt = alvo.dataset.tip;
    if (!txt) return;
    tipAlvo = alvo;
    tip.textContent = txt;
    tip.hidden = false;
    const r = alvo.getBoundingClientRect(), t = tip.getBoundingClientRect();
    let x = r.left + r.width / 2 - t.width / 2;
    x = Math.max(8, Math.min(x, innerWidth - t.width - 8));
    let y = r.top - t.height - 8, abaixo = false;
    if (y < 8) { y = r.bottom + 8; abaixo = true; }
    tip.style.left = x + "px"; tip.style.top = y + "px";
    tip.classList.toggle("below", abaixo);
    tip.classList.add("on");
  }
  function escondeTip() { tipAlvo = null; tip.classList.remove("on"); tip.hidden = true; }
  document.addEventListener("mouseover", e => {
    const a = e.target.closest?.("[data-tip]");
    if (a !== tipAlvo) { if (a) mostraTip(a); else escondeTip(); }
  });
  document.addEventListener("focusin", e => { const a = e.target.closest?.("[data-tip]"); if (a) mostraTip(a); });
  document.addEventListener("focusout", escondeTip);
  addEventListener("scroll", escondeTip, true);

  // ------------------------------------------------------------ animações
  const semAnimacao = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  /** Conta de `de` até `ate` no elemento (formato pt-BR). */
  function contar(node, ate, { de = 0, ms = 900, fmt = fmtN } = {}) {
    if (semAnimacao() || de === ate) { node.textContent = fmt(ate); return; }
    const t0 = performance.now();
    const passo = agora => {
      const p = Math.min(1, (agora - t0) / ms), ease = 1 - Math.pow(1 - p, 3);
      node.textContent = fmt(de + (ate - de) * ease);
      if (p < 1) requestAnimationFrame(passo);
    };
    requestAnimationFrame(passo);
  }
  /** Reinicia uma animação CSS (classe) mesmo se ela já tiver rodado. */
  function reanima(node, cls) { node.classList.remove(cls); void node.offsetWidth; node.classList.add(cls); }

  // ------------------------------------------------------------ mês de referência
  const mes = $("#mes");
  const hoje = new Date();
  mes.value = String(hoje.getMonth() + 1).padStart(2, "0") + "/" + hoje.getFullYear();
  const mesOk = () => /^(0[1-9]|1[0-2])\/\d{4}$/.test(mes.value);
  let tMes;
  mes.addEventListener("input", () => {
    const d = mes.value.replace(/\D/g, "").slice(0, 6);
    mes.value = d.length > 2 ? d.slice(0, 2) + "/" + d.slice(2) : d;
    clearTimeout(tMes);
    if (mesOk() && S.sid && S.est && (S.est.pbf || S.est.ge) && mes.value !== S.est.mes_ref) {
      tMes = setTimeout(async () => {
        const fd = new FormData(); fd.append("mes_ref", mes.value);
        const r = await fetch(`/api/sessao/${S.sid}/mes`, { method: "PUT", body: fd });
        if (r.ok) { aplicar(await r.json()); toast("ok", "Mês de referência atualizado", mes.value, 2500); }
      }, 500);
    }
  });

  // ------------------------------------------------------------ status de cada arquivo
  function statusBox(k, nodes) { $(`[data-status=${k}]`).replaceChildren(...[].concat(nodes)); }
  function mini(k, pct, indet) {
    const m = $(`[data-mini=${k}]`);
    m.hidden = pct === null;
    m.classList.toggle("indet", !!indet);
    if (pct !== null) $(".mini-bar", m).style.width = pct + "%";
  }
  function pintaOk(k, info) {
    const nodes = [el("div", { className: "ok", textContent: `✔ ${info.nome} — ${fmtN(info.total)} registros lidos` })];
    if (info.lidos > info.total) nodes[0].textContent += ` (${fmtN(info.lidos - info.total)} ignorados)`;
    if (info.avisos?.length) nodes.push(el("ul", {}, info.avisos.map(a => itemAviso(k, a))));
    statusBox(k, nodes);
    const d = $(`[data-drop=${k}]`);
    d.classList.add("has");
    $(`[data-file=${k}]`).textContent = info.nome;
  }
  // ------------------------------------------------------------ avisos com identificação das linhas
  const identTxt = x => `Linha ${x.linha}: ${x.nome || "(sem nome)"}` + (x.nasc ? ` — ${x.nasc}` : "");
  /** Um aviso. Se ele cita linhas, o próprio texto vira link que abre o diálogo com os dados. */
  function itemAviso(k, a) {
    if (!a.linhas?.length) return el("li", { textContent: a.texto });
    // span (e não <button>) para o texto quebrar linha normalmente junto do marcador da lista
    const link = el("span", { className: "av-link", textContent: a.texto, tabIndex: 0 });
    link.setAttribute("role", "button");
    link.dataset.tip = a.total === 1 ? "Ver dados da linha" : `Ver dados das ${fmtN(a.total)} linhas`;
    link.addEventListener("click", () => abrirAviso(k, a));
    link.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); abrirAviso(k, a); } });
    return el("li", {}, link);
  }
  /** Diálogo com os principais dados das linhas citadas no aviso. */
  function abrirAviso(k, a) {
    const dlg = $("#det");
    if (typeof dlg.showModal !== "function") { alert(a.linhas.map(identTxt).join("\n")); return; }
    const cols = [["linha", "Linha"], ["nome", "Nome do aluno"], ["nasc", "D. Nasc."], ["nis", "NIS"],
                  ["turma", "Turma"], ["escola", "Escola"]].filter(([c]) => a.linhas.some(x => x[c]));
    const campo = a.linhas.find(x => x.campo && x.campo !== "Nome do aluno" && x.campo !== "Data de nascimento")?.campo;
    if (campo) cols.push(["valor", campo + " no arquivo"]);
    else if (a.linhas.some(x => x.campo === "Data de nascimento")) cols.find(c => c[0] === "nasc")?.splice(1, 1, "D. Nasc. no arquivo");
    $("#det-title").textContent = `Aviso — ${NOMES[k]}`;
    $("#det-msg").textContent = a.texto;
    $("#det-table").replaceChildren(el("table", {},
      el("thead", {}, el("tr", {}, cols.map(([, l]) => el("th", { textContent: l })))),
      el("tbody", {}, a.linhas.map(x => el("tr", {}, cols.map(([c]) =>
        el("td", { className: ["linha", "nasc", "nis", "turma"].includes(c) ? "c" : (c === "valor" ? "val" : ""),
                   textContent: x[c] || (c === "valor" || c === "nasc" ? "(vazio)" : ""), title: x[c] || "" })))))));
    $("#det-nota").textContent = a.total > a.linhas.length
      ? `Mostrando as primeiras ${fmtN(a.linhas.length)} de ${fmtN(a.total)} linhas.` : "";
    dlg.showModal();
  }
  $("#det-close").addEventListener("click", () => $("#det").close());
  $("#det").addEventListener("click", e => { if (e.target === e.currentTarget) e.currentTarget.close(); });

  function pintaErro(k, j) {
    const nodes = [el("div", { className: "errbox", role: "alert" },
      el("b", { textContent: "✖ Não foi possível importar. " }), j.erro || "Erro desconhecido.",
      j.notificado ? el("small", { textContent: "O administrador foi avisado desse erro." }) : "")];
    const d = j.detalhe;
    if (d?.encontradas?.length) {
      nodes.push(el("small", { textContent: `Colunas encontradas na linha ${d.linha_cabecalho}: ${d.encontradas.join(" · ")}` }));
    }
    statusBox(k, nodes);
  }

  // ------------------------------------------------------------ aplicar estado do servidor
  function aplicar(e) {
    S.est = e; S.sid = e.sid; S.abas = e.abas; S.regras = e.regras; S.curtas = e.regras_curtas || S.curtas || {};
    store.set("sid", e.sid);
    ["pbf", "ge"].forEach(k => {
      if (e[k]) pintaOk(k, e[k]);
      else { statusBox(k, []); $(`[data-drop=${k}]`).classList.remove("has"); $(`[data-file=${k}]`).textContent = ""; }
    });
    if (e.mes_ref) mes.value = e.mes_ref;
    const cnt = e.resumo ? { localizados: e.resumo.localizados, "nao-localizados": e.resumo.nao_localizados,
                             possiveis: e.resumo.possiveis } : {};
    if (e.pbf) cnt.pbf = e.pbf.total;
    if (e.ge) cnt.ge = e.ge.total;
    const liberada = { pbf: !!e.pbf, ge: !!e.ge, localizados: !!e.resumo, "nao-localizados": !!e.resumo,
                       possiveis: !!e.resumo };
    $$(".tab").forEach(t => {
      const k = t.dataset.tab;
      if (k === "dados") return;
      t.disabled = !liberada[k];
      $(".n", t).textContent = liberada[k] ? fmtN(cnt[k]) : "";
    });
    $("#btn-limpar").hidden = !(e.pbf || e.ge);
    $("#resultado").hidden = !e.resumo;
    if (e.resumo) mostrarResultado(e.resumo);
    if (S.tab !== "dados") { if (!liberada[S.tab]) goTab("dados"); else carregar(); }
  }

  let ultimo = null;  // último resumo exibido (para animar só o que mudou)
  function mostrarResultado(r) {
    const antes = ultimo || {};
    const novo = !ultimo;
    ultimo = r;
    const fmtPct = n => `(${n.toLocaleString("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%)`;
    [["#s-pbf", "pbf"], ["#s-ge", "ge"], ["#s-loc", "localizados"], ["#s-nao", "nao_localizados"], ["#s-pos", "possiveis"]]
      .forEach(([sel, k]) => contar($(sel), r[k] || 0, { de: antes[k] || 0, fmt: n => fmtN(Math.round(n)) }));
    contar($("#s-pct"), r.pct, { de: antes.pct || 0, fmt: fmtPct });
    if (novo) reanima($("#stats"), "anim");
    const meter = $("#s-meter");
    if (novo) meter.style.width = "0";
    requestAnimationFrame(() => requestAnimationFrame(() => { meter.style.width = Math.min(100, r.pct) + "%"; }));

    const ul = $("#rules"); ul.replaceChildren();
    const max = Math.max(1, ...Object.values(r.por_regra));
    const fills = [];
    Object.entries(r.por_regra).forEach(([k, v], i) => {
      const pct = r.localizados ? Math.round(v / r.localizados * 100) : 0;
      const fill = el("div", { className: "fill" });
      fill.style.transitionDelay = `${120 + i * 90}ms`;
      fills.push([fill, v / max * 100]);
      const cnt = el("span", { className: "cnt" });
      contar(cnt, v, { de: novo ? 0 : (antes.por_regra?.[k] || 0), fmt: n => fmtN(Math.round(n)) });
      ul.append(el("li", { style: `--i:${i}` },
        el("span", { className: "code", textContent: k, tabIndex: 0,
          ariaLabel: `${k}: ${S.curtas[k] || S.regras[k]}` }),
        el("div", {}, el("div", { className: "desc", textContent: S.regras[k] }),
          el("div", { className: "track" }, fill)),
        cnt));
      const code = $(".code", ul.lastChild);
      code.dataset.tip = `${k} — ${S.curtas[k] || S.regras[k]}` + (v ? ` · ${fmtN(v)} aluno(s), ${pct}% dos localizados` : "");
    });
    reanima(ul, "anim");
    // as barras crescem do zero até o valor (transição CSS)
    requestAnimationFrame(() => requestAnimationFrame(() => fills.forEach(([f, w]) => { f.style.width = w + "%"; })));
    const v = $("#varias");
    v.hidden = !r.varias;
    if (r.varias) v.textContent = `${r.varias} aluno(s) localizado(s) possuem mais de uma matrícula; o sistema mostra a de melhor regra e indica as demais com “+n”.`;
    $("#meta-info").textContent =
      `Mês de referência ${r.mes_ref}` + (r.emitido_em ? ` · Arquivo do Sistema Presença emitido em ${r.emitido_em}` : "") +
      ` · Regras aplicadas na ordem: ${Object.keys(r.por_regra).join(" › ")}.`;
  }

  // ------------------------------------------------------------ envio (um por vez, em fila)
  let fila = Promise.resolve();
  function enviar(k, f) {
    fila = fila.then(() => new Promise(done => {
      if (!/\.csv$/i.test(f.name)) {
        pintaErro(k, { erro: `O arquivo “${f.name}” não é .csv.` });
        toast("err", `Arquivo inválido (${NOMES[k]})`, `“${f.name}” não é um arquivo .csv.`); return done();
      }
      if (!mesOk()) {
        toast("err", "Mês de referência inválido", "Informe no formato MM/AAAA antes de importar."); mes.focus(); return done();
      }
      statusBox(k, el("div", { textContent: `Enviando ${f.name} (${fmtSize(f.size)})…` }));
      mini(k, 0);
      const fd = new FormData();
      fd.append("arquivo", f); fd.append("mes_ref", mes.value); fd.append("sid", S.sid || "");
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/arquivo/" + k);
      xhr.upload.onprogress = e => { if (e.lengthComputable) mini(k, Math.round(e.loaded / e.total * 90)); };
      xhr.upload.onload = () => { mini(k, 100, true); statusBox(k, el("div", { textContent: "Lendo e validando o arquivo…" })); };
      xhr.onerror = () => {
        mini(k, null); pintaErro(k, { erro: "Não foi possível conectar ao servidor." });
        toast("err", "Falha de conexão", "Não foi possível enviar o arquivo."); done();
      };
      xhr.onload = () => {
        mini(k, null);
        let j = {}; try { j = JSON.parse(xhr.responseText); } catch {}
        if (xhr.status !== 200) {
          pintaErro(k, { erro: j.erro || `Erro ${xhr.status} no servidor.`, detalhe: j.detalhe, notificado: j.notificado });
          toast("err", `Falha ao importar — ${NOMES[k]}`, j.erro || `Erro ${xhr.status}`);
          return done();
        }
        aplicar(j);
        toast("ok", `${NOMES[k]} importado`, `${fmtN(j[k].total)} registros lidos.` + (j[k].avisos.length ? " Há avisos — veja abaixo do campo." : ""));
        if (j.resumo) {
          toast("ok", "Cruzamento concluído", `${fmtN(j.resumo.localizados)} localizados · ${fmtN(j.resumo.nao_localizados)} continuam não localizados` +
            (j.resumo.possiveis ? ` · ${fmtN(j.resumo.possiveis)} possíveis localizados para conferir.` : "."));
        }
        done();
      };
      xhr.send(fd);
    }));
  }

  ["pbf", "ge"].forEach(k => {
    const input = $("#file-" + k), drop = $(`[data-drop=${k}]`);
    input.addEventListener("change", e => { if (e.target.files[0]) enviar(k, e.target.files[0]); input.value = ""; });
    ["dragenter", "dragover"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add("over"); }));
    ["dragleave", "drop"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove("over"); }));
    drop.addEventListener("drop", e => { if (e.dataTransfer.files[0]) enviar(k, e.dataTransfer.files[0]); });
  });
  // soltar um arquivo fora das caixas não deve abrir o arquivo no navegador
  ["dragover", "drop"].forEach(ev => window.addEventListener(ev, e => e.preventDefault()));

  // ------------------------------------------------------------ abas
  function goTab(k) {
    S.tab = k;
    $$(".tab").forEach(t => t.setAttribute("aria-selected", String(t.dataset.tab === k)));
    $("#panel-dados").hidden = k !== "dados";
    $("#panel-lista").hidden = k === "dados";
    if (k !== "dados") { S.list = { page: 1, q: "", per: +$("#per").value, ordem: "", dir: "" }; $("#q").value = ""; carregar(); }
    window.scrollTo({ top: 0 });
  }
  $$(".tab").forEach(t => t.addEventListener("click", () => !t.disabled && goTab(t.dataset.tab)));
  $$("[data-go]").forEach(b => b.addEventListener("click", () => goTab(b.dataset.go)));

  // ------------------------------------------------------------ lista
  let reqId = 0;
  async function carregar() {
    const id = ++reqId, k = S.tab, L = S.list;
    const u = `/api/sessao/${S.sid}/dados/${k}?page=${L.page}&per=${L.per}&q=${encodeURIComponent(L.q)}${qOrdem()}`;
    let j;
    try {
      const r = await fetch(u);
      j = await r.json();
      if (!r.ok) throw new Error(j.erro || r.status);
    } catch (e) {
      if (id !== reqId) return;
      $("#tablewrap").replaceChildren(el("div", { className: "empty", textContent: String(e.message || e) }));
      if (/expirad/i.test(String(e.message))) { toast("warn", "Sessão expirada", "Importe os arquivos novamente."); resetSessao(); }
      return;
    }
    if (id !== reqId) return;
    L.page = j.page; L.ordem = j.ordem || ""; L.dir = j.dir || "";
    render(k, j);
  }

  const CENTRO = ["nis", "cpf", "nasc", "nasc_ge", "inep", "inep_ge", "turma"];
  const DICA_TH = { busca: "Regra que localizou o aluno (passe o mouse sobre o código)",
                    semelhanca: "Quanto os dados se parecem (nome, responsável e data de nascimento)" };
  function render(k, j) {
    const cols = S.abas[k].colunas;
    const vis = cols.filter(c => j.rows.some(r => (r[c.key] ?? "") !== ""));
    const usar = vis.length ? vis : cols;
    const thead = el("thead", {}, el("tr", {}, el("th", { className: "n", textContent: "N." }),
      usar.map(c => {
        const ativa = S.list.ordem === c.key;
        const seta = ativa ? (S.list.dir === "desc" ? "▼" : "▲") : "↕";
        const btn = el("button", { type: "button", className: "sort" + (ativa ? " on" : "") },
          c.label, el("span", { className: "arrow", textContent: seta, ariaHidden: "true" }));
        btn.addEventListener("click", () => ordenarPor(c.key));
        const th = el("th", { ariaSort: ativa ? (S.list.dir === "desc" ? "descending" : "ascending") : "none" }, btn);
        btn.dataset.tip = (DICA_TH[c.key] ? DICA_TH[c.key] + " · " : "") +
          (ativa ? `Ordem ${S.list.dir === "desc" ? "decrescente (Z→A, maior→menor)" : "crescente (A→Z, menor→maior)"} — clique para inverter`
                 : "Clique para ordenar por esta coluna");
        return th;
      })));
    const tbody = el("tbody");
    j.rows.forEach((r, i) => {
      const tr = el("tr", {}, el("td", { className: "n", textContent: j.offset + i + 1 }));
      usar.forEach(c => {
        const v = r[c.key] ?? "";
        const td = el("td", { title: v });
        if (c.key === "busca") {
          td.className = "c"; td.title = "";
          const b = el("span", { className: "badge", textContent: v, tabIndex: 0 });
          b.dataset.tip = `${v} — ${S.curtas[v] || S.regras[v] || ""}`;
          td.append(b);
          if (r.outras?.length) {
            const p = el("span", { className: "badge plus", textContent: "+" + r.outras.length, tabIndex: 0 });
            p.dataset.tip = "Também encontrado em: " + r.outras.map(o => `${o.turma} — ${o.escola} (${o.busca})`).join(" · ");
            td.append(p);
          }
        } else if (c.key === "semelhanca") {
          td.className = "c"; td.title = "";
          const n = parseInt(v, 10) || 0;
          const b = el("span", { className: "badge sim " + (n >= 90 ? "alta" : "media"), textContent: v, tabIndex: 0 });
          if (r.motivo) b.dataset.tip = r.motivo;
          td.append(b);
          if (r.outras?.length) {
            const p = el("span", { className: "badge plus", textContent: "+" + r.outras.length, tabIndex: 0 });
            p.dataset.tip = "Outros parecidos: " + r.outras.map(o => `${o.nome} (${o.semelhanca}) — ${o.turma} ${o.escola}`).join(" · ");
            td.append(p);
          }
        } else if (CENTRO.includes(c.key)) { td.className = "c"; td.textContent = v; }
        else td.textContent = v;
        if (k === "possiveis" && ["nome", "nome_ge", "nasc", "nasc_ge"].includes(c.key)) td.classList.add("cmp");
        tr.append(td);
      });
      tbody.append(tr);
    });
    const wrap = $("#tablewrap");
    wrap.replaceChildren(j.rows.length ? el("table", {}, thead, tbody)
      : el("div", { className: "empty", textContent: j.total ? "Nenhum registro corresponde à busca." : "Nenhum registro." }));
    wrap.scrollTop = 0;
    $("#cnt").textContent = fmtN(j.total);
    $("#cnt-f").textContent = j.filtrado !== j.total ? `· exibindo ${fmtN(j.filtrado)} na busca` : "";
    $("#p-info").textContent = `${j.page} / ${j.pages}`;
    $("#p-prev").disabled = j.page <= 1;
    $("#p-next").disabled = j.page >= j.pages;
    introAba(k);
  }

  /** Texto explicativo acima da tabela (só nas abas que precisam). */
  function introAba(k) {
    const lg = $("#legenda");
    if (k === "localizados") {
      lg.replaceChildren(el("b", { textContent: "Pesq. (regra de busca): " }),
        ...Object.keys(S.regras).map(c => {
          const chip = el("span", { className: "chip", tabIndex: 0 }, el("b", { textContent: c }), " " + (S.curtas[c] || ""));
          chip.dataset.tip = S.regras[c];
          return chip;
        }),
        el("span", { className: "muted small", textContent: " Quando mais de uma regra encontra o aluno, vale a primeira da lista." }));
    } else if (k === "possiveis") {
      lg.replaceChildren(
        el("b", { textContent: "Alunos com dados parecidos — confira antes de considerar localizados. " }),
        "Estes alunos não foram encontrados pelas regras exatas, mas existe no Gestor Escolar um registro com pelo menos ",
        el("b", { textContent: "dois" }),
        " destes dados muito parecidos: nome do aluno, nome do responsável (Filiação 1 ou 2) e data de nascimento. " +
        "Exemplos: nome com grafia diferente (GUILERME × GUILHERME), sobrenome a mais ou a menos, dia e mês invertidos. " +
        "Eles continuam também na aba “Alunos não localizados”.");
    } else { lg.hidden = true; return; }
    lg.className = "tab-intro" + (k === "possiveis" ? " warn" : "");
    lg.hidden = false;
  }

  /** Parâmetros de ordenação para as URLs (vazio = ordem padrão da aba). */
  function qOrdem() {
    const L = S.list;
    return L.ordem ? `&ordem=${encodeURIComponent(L.ordem)}&dir=${L.dir}` : "";
  }
  /** Clique no cabeçalho: mesma coluna inverte; nova coluna começa crescente (semelhança, decrescente). */
  function ordenarPor(col) {
    const L = S.list;
    if (L.ordem === col) L.dir = L.dir === "asc" ? "desc" : "asc";
    else { L.ordem = col; L.dir = col === "semelhanca" ? "desc" : "asc"; }
    L.page = 1;
    carregar();
  }

  let t0;
  $("#q").addEventListener("input", e => {
    clearTimeout(t0);
    t0 = setTimeout(() => { S.list.q = e.target.value; S.list.page = 1; carregar(); }, 250);
  });
  $("#per").addEventListener("change", e => { S.list.per = +e.target.value; S.list.page = 1; carregar(); });
  $("#p-prev").addEventListener("click", () => { S.list.page--; carregar(); });
  $("#p-next").addEventListener("click", () => { S.list.page++; carregar(); });

  // ------------------------------------------------------------ relatórios
  // PDF e CSV saem na mesma ordem da tela
  const urlRel = (ext, extra = "") => {
    const q = (extra ? extra + "&" : "?") + qOrdem().slice(1);
    return `/api/sessao/${S.sid}/relatorio/${S.tab}.${ext}${q === "?" ? "" : q}`;
  };
  const dialog = $("#viewer");
  function visualizar() {
    const url = urlRel("pdf");
    if (navigator.pdfViewerEnabled === false || matchMedia("(max-width:720px)").matches || typeof dialog.showModal !== "function") {
      window.open(url, "_blank", "noopener"); return;
    }
    $("#v-title").textContent = S.abas[S.tab].titulo;
    $("#v-open").href = url;
    $("#v-down").href = urlRel("pdf", "?baixar=1");
    $("#v-frame").src = url;
    dialog.showModal();
  }
  $("#v-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => { $("#v-frame").src = "about:blank"; });
  dialog.addEventListener("click", e => { if (e.target === dialog) dialog.close(); });
  function imprimir() {
    const f = el("iframe", { style: "position:fixed;right:0;bottom:0;width:0;height:0;border:0" });
    f.onload = () => {
      try { f.contentWindow.focus(); f.contentWindow.print(); }
      catch { window.open(urlRel("pdf"), "_blank", "noopener"); }
      setTimeout(() => f.remove(), 60000);
    };
    f.src = urlRel("pdf");
    document.body.append(f);
  }
  const baixar = url => { const a = el("a", { href: url, download: "" }); document.body.append(a); a.click(); a.remove(); };
  $("#b-ver").addEventListener("click", visualizar);
  $("#b-pdf").addEventListener("click", () => baixar(urlRel("pdf", "?baixar=1")));
  $("#b-csv").addEventListener("click", () => baixar(urlRel("csv")));
  $("#b-print").addEventListener("click", imprimir);

  // ------------------------------------------------------------ nova consulta / restaurar sessão
  function resetSessao() {
    if (S.sid) fetch(`/api/sessao/${S.sid}`, { method: "DELETE" }).catch(() => {});
    S.sid = null; S.est = null; ultimo = null; store.del("sid");
    aplicar({ sid: null, mes_ref: mes.value, pbf: null, ge: null, resumo: null, regras: S.regras, abas: S.abas });
    store.del("sid");
    goTab("dados");
  }
  $("#btn-limpar").addEventListener("click", resetSessao);

  (async () => {
    if (!S.sid) return;
    try {
      const r = await fetch(`/api/sessao/${S.sid}/estado`);
      if (!r.ok) throw 0;
      aplicar(await r.json());
    } catch { S.sid = null; store.del("sid"); }
  })();
})();
