// Atualização dos blocos por polling e as etapas de confirmação das ações de controle.
// Sem bibliotecas de fora: tudo é servido pelo próprio painel em 127.0.0.1.
(function () {
  "use strict";
  var meta = document.querySelector('meta[name="painel-token"]');
  var token = meta ? meta.getAttribute("content") : "";

  function recarregar(sec, extra) {
    if (!extra && sec.querySelector(".confirmacao")) return; // não apaga uma confirmação aberta
    fetch(sec.getAttribute("data-url") + (extra || ""), { cache: "no-store" })
      .then(function (r) { return r.ok ? r.text() : null; })
      .then(function (html) {
        if (html !== null && (extra || !sec.querySelector(".confirmacao"))) sec.innerHTML = html;
      })
      .catch(function () {});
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
      recarregar(sec, "?atualizar=1");
    }
  });
})();
