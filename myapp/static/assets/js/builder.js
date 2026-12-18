/* Build Your Hamper - 3 steps: basket -> gifts -> decorations.
 * The selection lives in the browser (and localStorage) until the last step;
 * only "Add Hamper to Cart" sends it to the server, which validates everything again. */
(function () {
    "use strict";
    var app = document.getElementById("bh-app");
    var cfgEl = document.getElementById("bh-config");
    if (!app || !cfgEl) return;

    var CFG = JSON.parse(cfgEl.textContent);
    var STORE_KEY = "mmh_builder_v1";
    var containers = {};
    CFG.containers.forEach(function (c) { containers[c.id] = c; });

    var state = load() || { step: 1, container: null, gift: {}, decor: {}, message: "" };
    if (state.container && !containers[state.container]) { state.container = null; state.gift = {}; state.decor = {}; }
    if (!state.container) state.step = 1;

    var $ = function (sel, root) { return (root || document).querySelector(sel); };
    var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

    /* ------------------------------------------------------------------ helpers */
    function money(n) {
        n = Number(n) || 0;
        return "₹" + n.toLocaleString("en-IN", { minimumFractionDigits: n % 1 ? 2 : 0, maximumFractionDigits: 2 });
    }
    function esc(s) {
        return String(s == null ? "" : s).replace(/[&<>"']/g, function (ch) {
            return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
        });
    }
    function save() {
        try { localStorage.setItem(STORE_KEY, JSON.stringify(state)); } catch (e) { /* private mode */ }
    }
    function load() {
        try {
            var s = JSON.parse(localStorage.getItem(STORE_KEY) || "null");
            if (s && typeof s === "object" && s.gift && s.decor) return s;
        } catch (e) { /* ignore */ }
        return null;
    }
    function csrf() {
        var el = document.querySelector("input[name=csrfmiddlewaretoken]");
        return el ? el.value : "";
    }
    var toastTimer;
    function toast(msg, kind) {
        var t = $("#bh-toast");
        t.textContent = msg;
        t.className = "bh-toast show" + (kind ? " " + kind : "");
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function () { t.className = "bh-toast"; }, 2800);
    }
    function container() { return state.container ? containers[state.container] : null; }
    function giftCount() {
        return Object.keys(state.gift).reduce(function (n, k) { return n + state.gift[k].qty; }, 0);
    }
    function decorCount() {
        return Object.keys(state.decor).reduce(function (n, k) { return n + state.decor[k].qty; }, 0);
    }
    function spaceLeft() {
        var c = container();
        if (!c || !c.capacity) return Infinity;
        return c.capacity - giftCount();
    }
    function total() {
        var c = container(), sum = c ? c.price : 0;
        ["gift", "decor"].forEach(function (kind) {
            Object.keys(state[kind]).forEach(function (k) { sum += state[kind][k].item.price * state[kind][k].qty; });
        });
        return Math.round(sum * 100) / 100;
    }
    function fitsCurrent(item) {
        return !!state.container && (item.fits_in || []).indexOf(state.container) !== -1;
    }

    /* ------------------------------------------------------------------ steps */
    function goTo(step, opts) {
        step = Math.max(1, Math.min(3, step));
        if (step > 1 && !state.container) { toast("Choose a basket first.", "warn"); step = 1; }
        if (step > 2 && !giftCount()) { toast("Add at least one gift to your hamper.", "warn"); step = 2; }
        if (step > 2 && spaceLeft() < 0) { toast("Your basket is over capacity - remove a few gifts.", "warn"); step = 2; }
        state.step = step;
        save();
        app.setAttribute("data-step", step);
        $$(".bh-panel").forEach(function (p) { p.hidden = Number(p.getAttribute("data-panel")) !== step; });
        $$(".bh-step").forEach(function (li) {
            var n = Number(li.getAttribute("data-step-link"));
            li.classList.toggle("is-active", n === step);
            li.classList.toggle("is-done", n < step || (n === 1 && !!state.container && step !== 1)
                || (n === 2 && giftCount() > 0 && step === 3));
            li.querySelector("button").setAttribute("aria-current", n === step ? "step" : "false");
        });
        $(".bh-steps-fill").style.width = ((step - 1) / 2 * 100) + "%";
        if (step === 2) grids.gift.ensure();
        if (step === 3) grids.decor.ensure();
        renderTray();
        if (!(opts && opts.noScroll)) {
            var top = $(".bh-steps").getBoundingClientRect().top + window.pageYOffset - 90;
            if (window.pageYOffset > top) window.scrollTo({ top: top, behavior: "smooth" });
        }
    }

    /* ------------------------------------------------------------------ step 1 */
    function renderContainers() {
        var html = CFG.containers.map(function (c) {
            var selected = state.container === c.id;
            return '<article class="bh-box' + (selected ? " is-selected" : "") + (c.in_stock ? "" : " is-out") + '">' +
                '<button type="button" class="bh-box-btn" data-container="' + c.id + '"' + (c.in_stock ? "" : " disabled") +
                ' aria-pressed="' + selected + '">' +
                '<span class="bh-box-media"><img src="' + esc(c.image) + '" alt="" loading="lazy">' +
                '<span class="bh-box-kind">' + esc(c.kind) + '</span>' +
                '<span class="bh-box-check"><i class="fas fa-check"></i></span></span>' +
                '<span class="bh-box-body">' +
                '<span class="bh-box-name">' + esc(c.name) + '</span>' +
                (c.description ? '<span class="bh-box-desc">' + esc(c.description) + '</span>' : "") +
                '<span class="bh-box-meta">' +
                (c.size ? '<span><i class="far fa-ruler-combined"></i> ' + esc(c.size) + '</span>' : "") +
                '<span><i class="far fa-gift"></i> ' + (c.capacity ? "Holds up to " + c.capacity + " gifts" : "No size limit") + '</span>' +
                '</span>' +
                '<span class="bh-box-foot"><strong>' + money(c.price) + '</strong>' +
                '<span class="bh-box-cta">' + (!c.in_stock ? "Out of stock" : selected ? "Selected" : "Choose") + '</span></span>' +
                '</span></button></article>';
        }).join("");
        $("#bh-containers").innerHTML = html;
    }

    function chooseContainer(id) {
        var c = containers[id];
        if (!c || !c.in_stock) return;
        var changed = state.container !== id;
        state.container = id;
        if (changed) {
            var dropped = [];
            ["gift", "decor"].forEach(function (kind) {
                Object.keys(state[kind]).forEach(function (k) {
                    if (!fitsCurrent(state[kind][k].item)) { dropped.push(state[kind][k].item.name); delete state[kind][k]; }
                });
            });
            if (dropped.length) toast(dropped.length + " item" + (dropped.length > 1 ? "s don't" : " doesn't") +
                " fit in " + c.name + " and " + (dropped.length > 1 ? "were" : "was") + " removed.", "warn");
            grids.gift.reset();
            grids.decor.reset();
        }
        $$("[data-container-name]").forEach(function (el) { el.textContent = c.name; });
        renderContainers();
        save();
        setTimeout(function () { goTo(2); }, changed ? 260 : 0);
    }

    /* ------------------------------------------------------------------ steps 2 & 3: item grids */
    function Grid(kind) {
        this.kind = kind;
        this.el = $('[data-grid="' + kind + '"]');
        this.sentinel = $('[data-sentinel="' + kind + '"]');
        this.toolbar = $('[data-toolbar="' + kind + '"]');
        this.chips = $(".bh-chips", this.toolbar);
        this.search = $("input[type=search]", this.toolbar);
        this.items = {};
        this.q = "";
        this.category = "";
        this.page = 0;
        this.hasMore = true;
        this.loading = false;
        this.token = 0;
        this.loadedFor = null;
        var self = this, timer;
        this.search.addEventListener("input", function () {
            clearTimeout(timer);
            timer = setTimeout(function () { self.q = self.search.value.trim(); self.restart(); }, 300);
        });
        this.chips.addEventListener("click", function (e) {
            var b = e.target.closest("[data-cat]");
            if (!b) return;
            self.category = b.getAttribute("data-cat");
            $$("[data-cat]", self.chips).forEach(function (x) {
                x.classList.toggle("is-active", x === b);
                x.setAttribute("aria-selected", x === b);
            });
            self.restart();
        });
        if ("IntersectionObserver" in window) {
            new IntersectionObserver(function (entries) {
                if (entries[0].isIntersecting) self.more();
            }, { rootMargin: "600px 0px" }).observe(this.sentinel);
        }
    }
    // also true when a fast scroll has already gone past the end of the list (e.g. into the footer)
    Grid.prototype.nearEnd = function () {
        return this.sentinel.getBoundingClientRect().top < window.innerHeight + 600;
    };
    Grid.prototype.reset = function () {
        this.q = ""; this.category = ""; this.search.value = "";
        this.loadedFor = null;
    };
    Grid.prototype.ensure = function () {
        if (this.loadedFor !== state.container) { this.loadedFor = state.container; this.restart(true); }
        else this.renderAll();
    };
    Grid.prototype.restart = function (withCategories) {
        this.token++;
        this.page = 0;
        this.hasMore = true;
        this.loading = false;
        this.items = {};
        this.order = [];
        this.el.innerHTML = skeletons(8);
        this.wantCategories = withCategories || this.wantCategories;
        this.more();
    };
    Grid.prototype.more = function () {
        if (this.loading || !this.hasMore || !state.container) return;
        var panel = this.el.closest(".bh-panel");
        if (panel.hidden) return;
        var self = this, token = this.token, page = this.page + 1;
        this.loading = true;
        this.sentinel.innerHTML = page > 1 ? '<span class="bh-spinner"></span> Loading more…' : "";
        var url = CFG.itemsUrl + "?kind=" + this.kind + "&container=" + state.container + "&page=" + page +
            "&q=" + encodeURIComponent(this.q) + "&category=" + encodeURIComponent(this.category);
        fetch(url, { headers: { "Accept": "application/json" }, credentials: "same-origin" })
            .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
            .then(function (data) {
                if (token !== self.token) return;
                self.loading = false;
                self.page = page;
                self.hasMore = !!data.has_more;
                if (page === 1) {
                    self.el.innerHTML = "";
                    if (data.categories && !self.q && !self.category) self.renderChips(data.categories);
                }
                var frag = document.createElement("div");
                data.items.forEach(function (item) {
                    if (self.items[item.id]) return;
                    self.items[item.id] = item;
                    self.order.push(item.id);
                    frag.insertAdjacentHTML("beforeend", self.card(item));
                });
                // a divider before the first item that doesn't fit this basket
                var firstMisfit = $(".bh-item.is-misfit", frag);
                if (firstMisfit && !$(".bh-divider", self.el)) {
                    firstMisfit.insertAdjacentHTML("beforebegin", '<div class="bh-divider"><span>Other ' +
                        (self.kind === "gift" ? "gifts" : "decorations") + " - these don't fit your " +
                        esc(container().name) + "</span></div>");
                }
                while (frag.firstChild) self.el.appendChild(frag.firstChild);
                if (page === 1 && !data.items.length) {
                    self.el.innerHTML = '<div class="bh-none"><i class="far fa-face-thinking"></i><p>' +
                        (self.q || self.category ? "Nothing matches your search." :
                            "No " + (self.kind === "gift" ? "gift items" : "decorations") + " are available yet.") +
                        "</p></div>";
                }
                self.sentinel.innerHTML = !self.hasMore && self.order.length > 8
                    ? '<span class="bh-end">You\'ve seen everything ✨</span>' : "";
                // the sentinel may still be on screen (short page) - keep loading
                if (self.hasMore) requestAnimationFrame(function () { if (self.nearEnd()) self.more(); });
            })
            .catch(function () {
                if (token !== self.token) return;
                self.loading = false;
                if (page === 1) self.el.innerHTML = "";
                self.sentinel.innerHTML = '<button type="button" class="bh-retry">Couldn\'t load items - tap to retry</button>';
                $(".bh-retry", self.sentinel).addEventListener("click", function () { self.more(); });
            });
    };
    Grid.prototype.renderChips = function (cats) {
        if (!cats.length) { this.chips.innerHTML = ""; return; }
        this.chips.innerHTML = ['<button type="button" role="tab" class="bh-chip is-active" data-cat="" aria-selected="true">All</button>']
            .concat(cats.map(function (c) {
                return '<button type="button" role="tab" class="bh-chip" data-cat="' + esc(c) + '" aria-selected="false">' + esc(c) + "</button>";
            })).join("");
    };
    Grid.prototype.card = function (item) {
        var sel = state[this.kind][item.id];
        var qty = sel ? sel.qty : 0;
        var fits = fitsCurrent(item);
        var cls = "bh-item" + (qty ? " is-selected" : "") + (fits ? "" : " is-misfit") + (item.in_stock ? "" : " is-out");
        var action;
        if (!item.in_stock) action = '<span class="bh-item-note">Out of stock</span>';
        else if (!fits) action = '<span class="bh-item-note"><i class="far fa-ban"></i> Doesn\'t fit</span>';
        else if (!qty) action = '<button type="button" class="bh-add' +
            (this.kind === "gift" && spaceLeft() <= 0 ? " is-full" : "") + '" data-add="' + item.id + '">ADD <i class="far fa-plus"></i></button>';
        else action = '<div class="bh-qty" role="group" aria-label="Quantity for ' + esc(item.name) + '">' +
            '<button type="button" data-dec="' + item.id + '" aria-label="Remove one">' + (qty === 1 ? '<i class="far fa-trash-can"></i>' : "−") + '</button>' +
            "<span>" + qty + "</span>" +
            '<button type="button" data-inc="' + item.id + '" aria-label="Add one"' +
            (qty >= item.max || (this.kind === "gift" && spaceLeft() <= 0) ? " disabled" : "") + ">+</button></div>";
        return '<article class="' + cls + '" data-item="' + item.id + '">' +
            '<div class="bh-item-media"><img src="' + esc(item.image) + '" alt="" loading="lazy">' +
            (fits ? '<span class="bh-fit"><i class="fas fa-circle-check"></i> Fits your basket</span>' : "") +
            (qty ? '<span class="bh-in">' + qty + " in hamper</span>" : "") + "</div>" +
            '<div class="bh-item-body">' +
            (item.category ? '<span class="bh-item-cat">' + esc(item.category) + "</span>" : "") +
            '<h3 class="bh-item-name">' + esc(item.name) + "</h3>" +
            (item.description ? '<p class="bh-item-desc">' + esc(item.description) + "</p>" : "") +
            '<div class="bh-item-foot"><strong>' + money(item.price) + "</strong>" + action + "</div>" +
            "</div></article>";
    };
    Grid.prototype.refresh = function (id) {
        var el = $('[data-item="' + id + '"]', this.el);
        if (el && this.items[id]) el.outerHTML = this.card(this.items[id]);
    };
    Grid.prototype.renderAll = function () {
        var self = this;
        Object.keys(this.items).forEach(function (id) { self.refresh(id); });
    };

    function skeletons(n) {
        var s = "";
        for (var i = 0; i < n; i++) s += '<div class="bh-item bh-skel"><div class="bh-item-media"></div><div class="bh-item-body"><i></i><i></i><i></i></div></div>';
        return s;
    }

    var grids = { gift: new Grid("gift"), decor: new Grid("decor") };
    var tray = $("#bh-tray");
    var scrollQueued = false;
    window.addEventListener("scroll", function () {
        if (scrollQueued) return;
        scrollQueued = true;
        requestAnimationFrame(function () {
            scrollQueued = false;
            var g = grids[state.step === 3 ? "decor" : "gift"];
            if (state.step > 1 && g.nearEnd()) g.more();
        });
    }, { passive: true });


    /* ------------------------------------------------------------------ selection */
    function change(kind, id, delta) {
        var grid = grids[kind];
        var item = grid.items[id] || (state[kind][id] && state[kind][id].item);
        if (!item) return;
        var cur = state[kind][id] ? state[kind][id].qty : 0;
        var next = cur + delta;
        if (delta > 0) {
            if (!fitsCurrent(item) || !item.in_stock) return;
            if (next > item.max) { toast("You can add up to " + item.max + " of " + item.name + ".", "warn"); return; }
            if (kind === "gift" && spaceLeft() <= 0) {
                toast("Your " + container().name + " is full! Choose a bigger basket or remove something.", "warn");
                pulse("#bh-capacity");
                return;
            }
        }
        if (next <= 0) delete state[kind][id];
        else state[kind][id] = { item: item, qty: next };
        save();
        if (kind === "gift") grid.renderAll(); else grid.refresh(id);
        renderTray();
        if (delta > 0) {
            flyToTray(id, grid);
            if (cur === 0) toast(item.name + " added to your hamper", "ok");
        }
    }

    function flyToTray(id, grid) {
        var img = $('[data-item="' + id + '"] img', grid.el);
        var target = tray.classList.contains("is-open") ? $("#bh-tray-list") : $(".bh-tray-icon");
        if (!img || !target || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return bump();
        var a = img.getBoundingClientRect(), b = target.getBoundingClientRect();
        var ghost = img.cloneNode();
        ghost.className = "bh-ghost";
        ghost.style.cssText = "left:" + a.left + "px;top:" + a.top + "px;width:" + a.width + "px;height:" + a.height + "px";
        document.body.appendChild(ghost);
        requestAnimationFrame(function () {
            ghost.style.transform = "translate(" + (b.left + b.width / 2 - a.left - a.width / 2) + "px," +
                (b.top + b.height / 2 - a.top - a.height / 2) + "px) scale(.15)";
            ghost.style.opacity = ".3";
        });
        setTimeout(function () { ghost.remove(); bump(); }, 650);
    }
    function bump() { pulse("#bh-tray"); }
    function pulse(sel) {
        var el = $(sel);
        if (!el) return;
        el.classList.remove("bh-pulse");
        void el.offsetWidth;
        el.classList.add("bh-pulse");
    }

    /* ------------------------------------------------------------------ tray */
    function renderTray() {
        var c = container();
        var rows = [];
        if (c) {
            rows.push('<div class="bh-line bh-line--base"><img src="' + esc(c.image) + '" alt="">' +
                '<div><span class="bh-line-tag">Basket</span><strong>' + esc(c.name) + "</strong>" +
                "<small>" + (c.capacity ? "Holds " + c.capacity + " gifts" : "No size limit") + "</small></div>" +
                '<span class="bh-line-price">' + money(c.price) + "</span>" +
                '<button type="button" class="bh-line-x" data-go="1" aria-label="Change basket"><i class="far fa-pen"></i></button></div>');
        }
        [["gift", "Gifts"], ["decor", "Decorations"]].forEach(function (pair) {
            var keys = Object.keys(state[pair[0]]);
            if (!keys.length) return;
            rows.push('<div class="bh-line-group">' + pair[1] + "</div>");
            keys.forEach(function (k) {
                var s = state[pair[0]][k];
                rows.push('<div class="bh-line"><img src="' + esc(s.item.image) + '" alt="">' +
                    "<div><strong>" + esc(s.item.name) + "</strong><small>" + s.qty + " × " + money(s.item.price) + "</small></div>" +
                    '<span class="bh-line-price">' + money(s.item.price * s.qty) + "</span>" +
                    '<button type="button" class="bh-line-x" data-remove="' + pair[0] + ":" + k + '" aria-label="Remove ' +
                    esc(s.item.name) + '"><i class="far fa-xmark"></i></button></div>');
            });
        });
        if (!c) rows.push('<div class="bh-tray-empty"><i class="far fa-basket-shopping"></i><p>Your hamper is empty.<br>Choose a basket to begin.</p></div>');
        else if (!giftCount()) rows.push('<div class="bh-tray-empty bh-tray-empty--sm"><p>Now add some gifts you\'ll love ✨</p></div>');
        $("#bh-tray-list").innerHTML = rows.join("");

        var count = giftCount() + decorCount() + (c ? 1 : 0);
        $$("[data-tray-total]").forEach(function (el) { el.textContent = money(total()); });
        $("[data-tray-count]").textContent = count;
        $("[data-tray-count-pill]").textContent = count + (count === 1 ? " item" : " items");
        $("[data-tray-summary]").textContent = !c ? "Start by choosing a basket"
            : c.name + " · " + giftCount() + " gift" + (giftCount() === 1 ? "" : "s") +
              (decorCount() ? " · " + decorCount() + " decor" : "");

        var cta = $("[data-tray-cta]");
        if (state.step === 1) { cta.textContent = c ? "Continue to gifts" : "Choose a basket"; cta.disabled = !c; cta.setAttribute("data-action", "2"); }
        else if (state.step === 2) { cta.textContent = "Next: Decorate"; cta.disabled = !giftCount() || spaceLeft() < 0; cta.setAttribute("data-action", "3"); }
        else { cta.innerHTML = '<i class="far fa-bag-shopping"></i> Add Hamper to Cart'; cta.disabled = !giftCount(); cta.setAttribute("data-action", "cart"); }

        var shipNote = $("[data-ship-note]");
        var gap = CFG.freeShipping - total();
        shipNote.innerHTML = !c ? "" : gap > 0 ? '<i class="far fa-truck"></i> Add ' + money(gap) + " more for free shipping"
            : '<i class="far fa-truck"></i> Yay! This hamper ships free';

        // capacity meter
        if (c) {
            var cap = $("#bh-capacity");
            cap.hidden = !c.capacity;
            if (c.capacity) {
                var used = giftCount();
                $("[data-cap-used]", cap).textContent = used;
                $("[data-cap-total]", cap).textContent = c.capacity;
                $(".bh-capacity-bar span", cap).style.width = Math.min(100, used / c.capacity * 100) + "%";
                cap.classList.toggle("is-full", used >= c.capacity);
                cap.classList.toggle("is-over", used > c.capacity);
            }
        }
        $$("[data-need-gifts]").forEach(function (b) { b.disabled = !giftCount() || spaceLeft() < 0; });
        $$("[data-add-to-cart]").forEach(function (b) { b.disabled = !giftCount(); });
    }

    /* ------------------------------------------------------------------ submit */
    var submitting = false;
    function addToCart() {
        if (submitting) return;
        if (!state.container || !giftCount()) return goTo(2);
        submitting = true;
        $$("[data-add-to-cart], [data-tray-cta]").forEach(function (b) { b.disabled = true; b.classList.add("is-loading"); });
        var rows = function (kind) {
            return Object.keys(state[kind]).map(function (k) { return { id: Number(k), qty: state[kind][k].qty }; });
        };
        fetch(CFG.addUrl, {
            method: "POST", credentials: "same-origin",
            headers: { "Content-Type": "application/json", "X-CSRFToken": csrf(), "Accept": "application/json" },
            body: JSON.stringify({ container: state.container, items: rows("gift"), decor: rows("decor"), message: state.message })
        }).then(function (r) {
            return r.json().catch(function () { return { ok: false }; });
        }).then(function (data) {
            if (data && data.ok) {
                try { localStorage.removeItem(STORE_KEY); } catch (e) { /* ignore */ }
                app.classList.add("is-done");
                toast("Your hamper is in the cart! 🎁", "ok");
                setTimeout(function () { window.location.href = data.redirect || "/cart"; }, 700);
                return;
            }
            throw new Error((data && data.error) || "Couldn't add your hamper. Please try again.");
        }).catch(function (err) {
            submitting = false;
            $$("[data-add-to-cart], [data-tray-cta]").forEach(function (b) { b.classList.remove("is-loading"); });
            renderTray();
            toast(err.message && err.message.length > 3 ? err.message : "Couldn't add your hamper. Please try again.", "warn");
        });
    }

    /* ------------------------------------------------------------------ events */
    document.addEventListener("click", function (e) {
        var t = e.target.closest("button");
        if (!t || !app.contains(t)) return;
        if (t.hasAttribute("data-container")) return chooseContainer(Number(t.getAttribute("data-container")));
        if (t.hasAttribute("data-add") || t.hasAttribute("data-inc") || t.hasAttribute("data-dec")) {
            var kind = t.closest("[data-grid]").getAttribute("data-grid");
            var id = Number(t.getAttribute("data-add") || t.getAttribute("data-inc") || t.getAttribute("data-dec"));
            return change(kind, id, t.hasAttribute("data-dec") ? -1 : 1);
        }
        if (t.hasAttribute("data-remove")) {
            var parts = t.getAttribute("data-remove").split(":");
            var cur = state[parts[0]][parts[1]];
            if (cur) change(parts[0], Number(parts[1]), -cur.qty);
            return;
        }
        if (t.hasAttribute("data-go")) { closeTrayOnPhone(); return goTo(Number(t.getAttribute("data-go"))); }
        if (t.closest("[data-step-link]")) return goTo(Number(t.closest("[data-step-link]").getAttribute("data-step-link")));
        if (t.hasAttribute("data-add-to-cart")) return addToCart();
        if (t.hasAttribute("data-tray-cta")) {
            var action = t.getAttribute("data-action");
            closeTrayOnPhone();
            return action === "cart" ? addToCart() : goTo(Number(action));
        }
        if (t.hasAttribute("data-tray-toggle")) return toggleTray();
        if (t.hasAttribute("data-clear")) {
            if (!state.container || window.confirm("Start over? This clears your basket, gifts and decorations.")) {
                state = { step: 1, container: null, gift: {}, decor: {}, message: "" };
                $("#bh-message-input").value = "";
                updateMsgCount();
                grids.gift.reset(); grids.decor.reset();
                renderContainers();
                goTo(1);
            }
        }
    });

    var TRAY_KEY = "mmh_builder_tray_open";
    function isPhone() { return window.matchMedia("(max-width: 767px)").matches; }
    function setTray(open) {
        tray.classList.toggle("is-open", open);
        $$("[data-tray-toggle]").forEach(function (b) { b.setAttribute("aria-expanded", open); });
        $(".bh-tray-chevron").setAttribute("title", open ? "Close" : "Open");
        document.body.classList.toggle("bh-tray-open", open);
        try { localStorage.setItem(TRAY_KEY, open ? "1" : "0"); } catch (e) { /* ignore */ }
    }
    function toggleTray() { setTray(!tray.classList.contains("is-open")); }
    function closeTray() { setTray(false); }
    // on phones the open sheet covers the page, so moving between steps closes it;
    // on bigger screens the tray stays exactly as the shopper left it
    function closeTrayOnPhone() { if (isPhone() && tray.classList.contains("is-open")) closeTray(); }
    document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && tray.classList.contains("is-open")) closeTray();
    });
    // phones: tapping the dimmed page outside the sheet closes it
    document.addEventListener("click", function (e) {
        if (isPhone() && tray.classList.contains("is-open") && !tray.contains(e.target)) closeTray();
    });

    var msg = $("#bh-message-input");
    function updateMsgCount() { $("[data-msg-count]").textContent = msg.value.length; }
    msg.value = state.message || "";
    updateMsgCount();
    msg.addEventListener("input", function () {
        state.message = msg.value.slice(0, CFG.maxMessage);
        updateMsgCount();
        save();
    });

    /* ------------------------------------------------------------------ start */
    document.body.classList.add("bh-body");
    renderContainers();
    if (state.container) $$("[data-container-name]").forEach(function (el) { el.textContent = containers[state.container].name; });
    goTo(state.step || 1, { noScroll: true });
    // reopen the tray if it was open last time (phones always start with it closed)
    var wasOpen = false;
    try { wasOpen = localStorage.getItem(TRAY_KEY) === "1"; } catch (e) { /* ignore */ }
    setTray(wasOpen && !isPhone());
})();
