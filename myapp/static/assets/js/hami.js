/* Siya - AI gift assistant widget. Talks to /chat/api (see myapp/chatbot.py). */
(function () {
    "use strict";
    var root = document.getElementById("hami");
    if (!root) { return; }
    var api = root.dataset.api, resetUrl = root.dataset.reset;
    var launcher = document.getElementById("hami-launcher");
    var panel = document.getElementById("hami-panel");
    var body = document.getElementById("hami-body");
    var chips = document.getElementById("hami-chips");
    var form = document.getElementById("hami-form");
    var input = document.getElementById("hami-input");
    var send = form.querySelector(".hami-send");
    var csrf = (form.querySelector("[name=csrfmiddlewaretoken]") || {}).value || "";
    var OPEN_KEY = "hami-open";
    var loaded = false, busy = false, welcome = null;

    function escapeHtml(s) {
        return String(s).replace(/[&<>"']/g, function (c) {
            return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
        });
    }
    // Safe formatting: escape everything, then allow **bold**, line breaks and links to pages on this site.
    function format(text) {
        var html = escapeHtml(text);
        html = html.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
        html = html.replace(/(^|[\s(])(\/[a-z0-9][a-z0-9\-\/]*[a-z0-9])(?=[\s.,;:!?)]|$)/gi, function (m, pre, path) {
            return pre + '<a href="' + path + '">' + path + "</a>";
        });
        return html.replace(/\n/g, "<br>");
    }
    function scrollDown() { body.scrollTop = body.scrollHeight; }

    function addMessage(role, text) {
        var row = document.createElement("div");
        row.className = "hami-msg " + role;
        row.innerHTML = (role !== "user" ? '<span class="hami-mini" aria-hidden="true"><i class="far fa-gift"></i></span>' : "")
            + '<div class="hami-bubble">' + (role === "user" ? escapeHtml(text).replace(/\n/g, "<br>") : format(text)) + "</div>";
        if (role !== "user") { row.setAttribute("aria-label", "Siya says"); }
        body.appendChild(row);
        scrollDown();
        return row;
    }

    function addProducts(products) {
        if (!products || !products.length) { return; }
        var wrap = document.createElement("div");
        wrap.className = "hami-products";
        wrap.setAttribute("role", "list");
        products.forEach(function (p) {
            var card = document.createElement("div");
            card.className = "hami-card";
            card.setAttribute("role", "listitem");
            card.innerHTML =
                '<a href="' + escapeHtml(p.url) + '">' +
                '<img src="' + escapeHtml(p.image) + '" alt="" loading="lazy">' +
                '<div class="hami-card-body"><span class="hami-card-name">' + escapeHtml(p.name) + "</span>" +
                '<div class="hami-card-price">' + escapeHtml(p.price) + (p.mrp ? "<del>" + escapeHtml(p.mrp) + "</del>" : "") + "</div></div></a>" +
                '<div class="hami-card-body" style="padding-top:0">' +
                (p.in_stock
                    ? '<form method="post" action="' + escapeHtml(p.add_url) + '"><input type="hidden" name="csrfmiddlewaretoken" value="' + escapeHtml(csrf) + '">' +
                      '<input type="hidden" name="quantity" value="1"><button type="submit" class="hami-card-btn"><i class="far fa-bag-shopping"></i> Add to cart</button></form>'
                    : '<button type="button" class="hami-card-btn" disabled>Out of stock</button>') +
                "</div>";
            wrap.appendChild(card);
        });
        body.appendChild(wrap);
        scrollDown();
    }

    function setChips(list) {
        chips.innerHTML = "";
        (list || []).forEach(function (text) {
            var b = document.createElement("button");
            b.type = "button";
            b.className = "hami-chip";
            b.textContent = text;
            b.addEventListener("click", function () { ask(text); });
            chips.appendChild(b);
        });
        scrollDown();
    }

    function typing(on) {
        var el = body.querySelector(".hami-typing");
        if (on && !el) {
            el = document.createElement("div");
            el.className = "hami-msg bot hami-typing";
            el.innerHTML = '<span class="hami-mini" aria-hidden="true"><i class="far fa-gift"></i></span><div class="hami-bubble" aria-label="Siya is typing"><i></i><i></i><i></i></div>';
            body.appendChild(el);
            scrollDown();
        } else if (!on && el) {
            el.remove();
        }
    }

    function request(url, options) {
        options = options || {};
        options.headers = Object.assign({ "X-CSRFToken": csrf, "Content-Type": "application/json" }, options.headers || {});
        options.credentials = "same-origin";
        return fetch(url, options).then(function (r) {
            return r.json().catch(function () { return {}; }).then(function (data) {
                if (!r.ok) { throw new Error(data.error || "Something went wrong. Please try again."); }
                return data;
            });
        });
    }

    function load() {
        if (loaded) { return Promise.resolve(); }
        loaded = true;
        return request(api).then(function (data) {
            welcome = data;
            body.innerHTML = "";
            addMessage("bot", data.welcome);
            // re-draw the conversation, including the hamper cards each answer suggested
            (data.messages || []).forEach(function (m) {
                addMessage(m.role, m.text);
                if (m.products) { addProducts(m.products); }
            });
            setChips(data.messages && data.messages.length ? (data.last_suggestions || []) : data.suggestions);
        }).catch(function () {
            loaded = false;
            addMessage("error", "Siya can't connect right now. Please try again in a moment.");
        });
    }

    function ask(text) {
        text = (text || "").trim();
        if (!text || busy) { return; }
        busy = true;
        send.disabled = true;
        setChips([]);
        addMessage("user", text);
        input.value = "";
        autosize();
        typing(true);
        request(api, { method: "POST", body: JSON.stringify({ message: text }) }).then(function (data) {
            typing(false);
            addMessage("bot", data.reply);
            addProducts(data.products);
            setChips(data.suggestions);
        }).catch(function (err) {
            typing(false);
            addMessage("error", err.message);
        }).then(function () {
            busy = false;
            send.disabled = false;
            input.focus();
        });
    }

    function open(restoring) {
        root.classList.add("is-open");
        panel.hidden = false;
        launcher.setAttribute("aria-expanded", "true");
        try { sessionStorage.setItem(OPEN_KEY, "1"); } catch (e) { /* private mode */ }
        load().then(function () { scrollDown(); });
        if (restoring !== true) { setTimeout(function () { input.focus(); }, 60); }
    }
    function close() {
        root.classList.remove("is-open");
        panel.hidden = true;
        launcher.setAttribute("aria-expanded", "false");
        try { sessionStorage.removeItem(OPEN_KEY); } catch (e) { /* private mode */ }
        launcher.focus();
    }
    function autosize() {
        input.style.height = "auto";
        input.style.height = Math.min(input.scrollHeight, 110) + "px";
    }

    // on phones, opening a suggested hamper minimises the chat so the product page is fully visible;
    // the conversation stays saved and comes back when the launcher is tapped again
    var phone = window.matchMedia ? matchMedia("(max-width: 767px)") : { matches: false };
    body.addEventListener("click", function (e) {
        var link = e.target.closest && e.target.closest(".hami-card a[href]");
        if (link && phone.matches && !e.ctrlKey && !e.metaKey && !e.shiftKey) { close(); }
    });

    launcher.addEventListener("click", function () { open(); });
    panel.querySelector("[data-hami-close]").addEventListener("click", close);
    panel.querySelector("[data-hami-reset]").addEventListener("click", function () {
        if (busy) { return; }
        request(resetUrl, { method: "POST" }).then(function () {
            body.innerHTML = "";
            addMessage("bot", welcome ? welcome.welcome : "Hi! How can I help?");
            setChips(welcome ? welcome.suggestions : []);
        });
    });
    form.addEventListener("submit", function (e) { e.preventDefault(); ask(input.value); });
    input.addEventListener("input", autosize);
    input.addEventListener("keydown", function (e) {
        if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(input.value); }
    });
    document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && root.classList.contains("is-open")) { close(); }
    });

    // keep the chat open across page loads (e.g. after "Add to cart")
    try { if (sessionStorage.getItem(OPEN_KEY)) { open(true); } } catch (e) { /* private mode */ }
})();
