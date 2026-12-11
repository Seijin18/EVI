// Atualização dos blocos por polling e as etapas de confirmação das ações de controle.
// Sem bibliotecas de fora: tudo é servido pelo próprio painel em 127.0.0.1.
(function () {
  "use strict";
  var meta = document.querySelector('meta[name="painel-token"]');
  var token = meta ? meta.getAttribute("content") : "";

  // Filtro escolhido em cada bloco (id da seção -> valor). Fica em memória e volta a valer
  // depois de cada atualização do bloco; um valor que sumiu da tabela cai em "todos".
  var filtros = {};

  function aplicarFiltro(sec) {
    var botoes = sec.querySelectorAll("button[data-filtrar]");
    if (!botoes.length) return;
    var valor = filtros[sec.id] || "";
    var existe = false;
    botoes.forEach(function (b) { if (b.getAttribute("data-filtrar") === valor) existe = true; });
    if (!existe) valor = "";
    botoes.forEach(function (b) {
      b.setAttribute("aria-pressed", b.getAttribute("data-filtrar") === valor ? "true" : "false");
    });
    sec.querySelectorAll("tr[data-valor]").forEach(function (tr) {
      var mostra = valor === "" ||
        (valor === "@aberto" ? tr.hasAttribute("data-aberto") : tr.getAttribute("data-valor") === valor);
      tr.classList.toggle("oculto", !mostra);
    });
  }

  // Devolve true se trocou o conteúdo do bloco; false em erro (HTTP não 2xx ou rede).
  function recarregar(sec, extra) {
    if (!extra && sec.querySelector(".confirmacao")) return Promise.resolve(false); // não apaga uma confirmação aberta
    var opcoes = { cache: "no-store" };
    if (extra) opcoes.headers = { "X-Painel-Token": token }; // "atualizar" exige o token da página
    return fetch(sec.getAttribute("data-url") + (extra || ""), opcoes)
      .then(function (r) { return r.ok ? r.text() : null; })
      .then(function (html) {
        if (html !== null && (extra || !sec.querySelector(".confirmacao"))) {
          sec.innerHTML = html;
          aplicarFiltro(sec);
          return true;
        }
        return false;
      })
      .catch(function () { return false; });
  }

  function recarregarControles() {
    ["bloco-evi", "bloco-pc"].forEach(function (id) {
      var s = document.getElementById(id);
      if (s) recarregar(s);
    });
  }

  function post(url, corpo) {
    return fetch(url, {
      method: "POST",
      headers: { "X-Painel-Token": token, "Content-Type": "application/json" },
      body: JSON.stringify(corpo || {})
    }).then(function (r) { return r.text(); });
  }

  document.querySelectorAll("section[data-url]").forEach(function (sec) {
    var s = parseInt(sec.getAttribute("data-intervalo") || "30", 10);
    setInterval(function () { recarregar(sec); }, s * 1000);
  });

  document.addEventListener("click", function (ev) {
    var b = ev.target.closest("button[data-filtrar]");
    var sec = b ? b.closest("section") : null;
    if (!sec) return;
    filtros[sec.id] = b.getAttribute("data-filtrar");
    aplicarFiltro(sec);
  });

  // Tema: a escolha fica salva no painel (a janela roda em modo privado, sem localStorage).
  document.addEventListener("click", function (ev) {
    var t = ev.target.closest("button[data-tema]");
    if (!t) return;
    var valor = t.getAttribute("data-tema");
    document.documentElement.setAttribute("data-tema", valor);
    document.querySelectorAll("button[data-tema]").forEach(function (x) {
      x.setAttribute("aria-pressed", x === t ? "true" : "false");
    });
    post("/tema", { tema: valor });
  });

  document.addEventListener("click", function (ev) {
    var b = ev.target.closest("button[data-acao], button[data-confirmar], button[data-cancelar], button[data-atualizar]");
    if (!b) return;
    var sec = b.closest("section");
    var area = sec ? sec.querySelector(".acao-area") : null;
    if (b.hasAttribute("data-acao") && area) {
      document.querySelectorAll("button[data-acao]").forEach(function (x) { x.disabled = true; });
      post("/acao/" + b.getAttribute("data-acao") + "/preparar").then(function (html) {
        area.innerHTML = html;
        if (!area.querySelector(".confirmacao")) setTimeout(recarregarControles, 3000);
      });
    } else if (b.hasAttribute("data-confirmar") && area) {
      b.disabled = true;
      post("/acao/confirmar", { nonce: b.getAttribute("data-confirmar") }).then(function (html) {
        area.innerHTML = html;
        setTimeout(recarregarControles, 1000);
      });
    } else if (b.hasAttribute("data-cancelar") && area) {
      area.innerHTML = "";
      recarregarControles();
    } else if (b.hasAttribute("data-atualizar") && sec) {
      b.disabled = true;
      recarregar(sec, "?atualizar=1").then(function (trocou) {
        if (!trocou) b.disabled = false; // erro: o botão volta a funcionar
      });
    }
  });
})();
