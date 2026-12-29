/* Make My Hamper - storefront interactions (plain JavaScript, no jQuery). */
(function () {
    "use strict";

    // quantity steppers: <div class="mmh-qty" data-max="5"><button data-step="-1">..<input>..<button data-step="1">
    document.querySelectorAll(".mmh-qty[data-max]").forEach(function (box) {
        var input = box.querySelector("input");
        var max = parseInt(box.getAttribute("data-max"), 10) || 1;
        box.querySelectorAll("[data-step]").forEach(function (btn) {
            btn.addEventListener("click", function () {
                var value = (parseInt(input.value, 10) || 1) + parseInt(btn.getAttribute("data-step"), 10);
                input.value = Math.min(Math.max(value, 1), max);
            });
        });
        input.addEventListener("change", function () {
            var value = parseInt(input.value, 10) || 1;
            input.value = Math.min(Math.max(value, 1), max);
        });
    });

    var canHover = window.matchMedia("(hover: hover) and (pointer: fine)").matches;
    function each(list, fn) { Array.prototype.forEach.call(list, fn); }
    function loadDeferred(img) {
        if (img && img.dataset.src) { img.src = img.dataset.src; img.removeAttribute("data-src"); }
    }
    function isLoaded(img) { return img.complete && img.naturalWidth > 0; }

    // ---------------------------------------------------------------- product cards
    // Desktop: hovering a card plays through its photos. Touch: swipe left/right on the photo.
    // The extra photos are only downloaded the first time a shopper interacts with that card.
    each(document.querySelectorAll("[data-card-slides]"), function (slides) {
        var card = slides.closest(".mmh-card") || slides.parentNode;
        var imgs = slides.querySelectorAll("img");
        var dots = card.querySelectorAll(".mmh-card-dots span");
        var index = 0, timer = null, startTimer = null;

        function show(i) {
            index = (i + imgs.length) % imgs.length;
            each(imgs, function (img, n) { img.classList.toggle("is-active", n === index); });
            each(dots, function (dot, n) { dot.classList.toggle("is-active", n === index); });
        }
        function advance() {
            var next = imgs[(index + 1) % imgs.length];
            if (isLoaded(next)) { show(index + 1); }  // otherwise wait for it on the next tick
        }
        function stop() {
            clearTimeout(startTimer); clearInterval(timer); timer = null;
            show(0);
        }
        card.addEventListener("mouseenter", function () {
            if (!canHover) { return; }
            each(imgs, loadDeferred);
            clearTimeout(startTimer); clearInterval(timer);
            startTimer = setTimeout(function () { advance(); timer = setInterval(advance, 1300); }, 350);
        });
        card.addEventListener("mouseleave", stop);

        var startX = 0, startY = 0, swiped = false;
        slides.addEventListener("touchstart", function (e) {
            each(imgs, loadDeferred);
            startX = e.touches[0].clientX; startY = e.touches[0].clientY; swiped = false;
            card.classList.add("is-swiping");
        }, { passive: true });
        slides.addEventListener("touchmove", function (e) {
            var dx = e.touches[0].clientX - startX, dy = e.touches[0].clientY - startY;
            if (!swiped && Math.abs(dx) > 35 && Math.abs(dx) > Math.abs(dy) * 1.3) {
                swiped = true;
                show(index + (dx < 0 ? 1 : -1));
            }
        }, { passive: true });
        slides.addEventListener("touchend", function () {
            setTimeout(function () { card.classList.remove("is-swiping"); }, 1200);
        });
        slides.addEventListener("click", function (e) {
            if (swiped) { e.preventDefault(); swiped = false; }  // a swipe is not a tap on the product
        });
    });

    // ---------------------------------------------------------------- product detail gallery
    var gallery = document.querySelector("[data-gallery]");
    if (gallery) {
        var track = gallery.querySelector("[data-track]");
        var slides = track.querySelectorAll(".mmh-main-slide");
        var thumbs = gallery.querySelectorAll(".mmh-thumbs button");
        var dots = gallery.querySelectorAll(".mmh-gallery-dots span");
        var counter = gallery.querySelector("[data-current]");
        var area = gallery.querySelector("[data-zoom-area]");
        var lens = gallery.querySelector(".mmh-zoom-lens");
        var pane = gallery.querySelector(".mmh-zoom-pane");
        var info = document.querySelector(".mmh-pdp-info");
        var count = slides.length, current = 0, ZOOM = 2.5;

        var setActive = function (i) {
            current = i;
            each(slides, function (s, n) { s.classList.toggle("is-active", n === i); });
            each(thumbs, function (t, n) {
                t.classList.toggle("active", n === i);
                t.setAttribute("aria-selected", n === i ? "true" : "false");
            });
            each(dots, function (d, n) { d.classList.toggle("is-active", n === i); });
            if (counter) { counter.textContent = i + 1; }
            var thumb = thumbs[i], strip = thumb && thumb.parentNode;
            if (strip && (thumb.offsetTop < strip.scrollTop || thumb.offsetTop + thumb.offsetHeight > strip.scrollTop + strip.clientHeight)) {
                strip.scrollTop = thumb.offsetTop - 2;
            }
        };
        var go = function (i, smooth) {
            i = (i + count) % count;
            track.scrollTo({ left: i * track.clientWidth, behavior: smooth ? "smooth" : "auto" });
            setActive(i);
        };
        var settle;
        track.addEventListener("scroll", function () {  // swiping on touch screens
            clearTimeout(settle);
            settle = setTimeout(function () {
                var i = Math.round(track.scrollLeft / track.clientWidth);
                if (i !== current) { setActive(i); }
            }, 90);
        }, { passive: true });
        window.addEventListener("resize", function () { track.scrollLeft = current * track.clientWidth; });

        // Amazon-style: hovering a thumbnail shows that photo; clicking works on touch / keyboard
        each(thumbs, function (btn) {
            var i = parseInt(btn.dataset.index, 10);
            btn.addEventListener("mouseenter", function () { if (canHover) { go(i, false); } });
            btn.addEventListener("click", function () { go(i, true); });
        });
        each(area.querySelectorAll("[data-step]"), function (btn) {
            btn.addEventListener("click", function (e) {
                e.stopPropagation();
                go(current + parseInt(btn.dataset.step, 10), true);
            });
        });
        track.addEventListener("keydown", function (e) {
            if (e.key === "ArrowRight") { e.preventDefault(); go(current + 1, true); }
            if (e.key === "ArrowLeft") { e.preventDefault(); go(current - 1, true); }
            if (e.key === "Enter") { openViewer(current); }
        });

        // hover zoom: a lens over the photo and an enlarged pane beside it (wide screens),
        // or zooming inside the photo itself (narrower screens)
        var endZoom = function () {
            gallery.classList.remove("zoom-side", "zoom-inline");
            var img = slides[current] && slides[current].querySelector("img");
            if (img) { img.style.transformOrigin = ""; }
        };
        area.addEventListener("mousemove", function (e) {
            if (!canHover || e.target.closest("button")) { endZoom(); return; }
            var img = slides[current].querySelector("img");
            if (!isLoaded(img)) { return; }
            var r = area.getBoundingClientRect();
            var x = e.clientX - r.left, y = e.clientY - r.top;
            var infoBox = info && info.getBoundingClientRect();
            if (window.innerWidth < 1200 || !infoBox || infoBox.left < r.right) {
                gallery.classList.remove("zoom-side");
                gallery.classList.add("zoom-inline");
                img.style.transformOrigin = (x / r.width * 100) + "% " + (y / r.height * 100) + "%";
                return;
            }
            gallery.classList.remove("zoom-inline");
            gallery.classList.add("zoom-side");
            var g = gallery.getBoundingClientRect();
            pane.style.left = (infoBox.left - g.left) + "px";
            pane.style.top = (r.top - g.top) + "px";
            pane.style.width = infoBox.width + "px";
            pane.style.height = r.height + "px";
            // the photo is shown with object-fit: cover, so work out the drawn size and crop
            var scale = Math.max(r.width / img.naturalWidth, r.height / img.naturalHeight);
            var drawnW = img.naturalWidth * scale, drawnH = img.naturalHeight * scale;
            var cropX = (drawnW - r.width) / 2, cropY = (drawnH - r.height) / 2;
            var lensW = Math.min(infoBox.width / ZOOM, r.width), lensH = Math.min(r.height / ZOOM, r.height);
            var lx = Math.max(0, Math.min(x - lensW / 2, r.width - lensW));
            var ly = Math.max(0, Math.min(y - lensH / 2, r.height - lensH));
            lens.style.width = lensW + "px"; lens.style.height = lensH + "px";
            lens.style.left = lx + "px"; lens.style.top = ly + "px";
            pane.style.backgroundImage = 'url("' + (img.currentSrc || img.src) + '")';
            pane.style.backgroundSize = (drawnW * ZOOM) + "px " + (drawnH * ZOOM) + "px";
            pane.style.backgroundPosition = (-(lx + cropX) * ZOOM) + "px " + (-(ly + cropY) * ZOOM) + "px";
        });
        area.addEventListener("mouseleave", endZoom);
        area.addEventListener("click", function (e) {
            if (e.target.closest("button") && !e.target.closest("[data-open-viewer]")) { return; }
            endZoom();
            openViewer(current);
        });

        // full-screen viewer
        var viewer = document.querySelector("[data-viewer]");
        var vtrack = viewer.querySelector("[data-viewer-track]");
        var vslides = vtrack.querySelectorAll(".mmh-viewer-slide");
        var vthumbs = viewer.querySelectorAll("[data-viewer-index]");
        var vcount = viewer.querySelector("[data-viewer-current]");
        var vcurrent = 0, lastFocus = null, vsettle;
        var vActive = function (i) {
            vcurrent = i;
            each(vthumbs, function (t, n) { t.classList.toggle("active", n === i); });
            if (vcount) { vcount.textContent = i + 1; }
        };
        var vGo = function (i, smooth) {
            i = (i + vslides.length) % vslides.length;
            vtrack.scrollTo({ left: i * vtrack.clientWidth, behavior: smooth ? "smooth" : "auto" });
            vActive(i);
        };
        var openViewer = function (i) {
            lastFocus = document.activeElement;
            each(vtrack.querySelectorAll("img"), loadDeferred);
            viewer.hidden = false;
            document.body.classList.add("mmh-no-scroll");
            vGo(i, false);
            viewer.querySelector("[data-close-viewer]").focus();
        };
        var closeViewer = function () {
            viewer.hidden = true;
            document.body.classList.remove("mmh-no-scroll");
            go(vcurrent, false);  // the page gallery follows what was viewed last
            if (lastFocus) { lastFocus.focus(); }
        };
        vtrack.addEventListener("scroll", function () {
            clearTimeout(vsettle);
            vsettle = setTimeout(function () {
                var i = Math.round(vtrack.scrollLeft / vtrack.clientWidth);
                if (i !== vcurrent) { vActive(i); }
            }, 90);
        }, { passive: true });
        each(viewer.querySelectorAll("[data-viewer-step]"), function (btn) {
            btn.addEventListener("click", function () { vGo(vcurrent + parseInt(btn.dataset.viewerStep, 10), true); });
        });
        each(vthumbs, function (btn) {
            btn.addEventListener("click", function () { vGo(parseInt(btn.dataset.viewerIndex, 10), true); });
        });
        viewer.querySelector("[data-close-viewer]").addEventListener("click", closeViewer);
        document.addEventListener("keydown", function (e) {
            if (viewer.hidden) { return; }
            if (e.key === "Escape") { closeViewer(); }
            else if (e.key === "ArrowRight") { vGo(vcurrent + 1, true); }
            else if (e.key === "ArrowLeft") { vGo(vcurrent - 1, true); }
            else if (e.key === "Tab") {  // keep keyboard focus inside the dialog
                var focusable = viewer.querySelectorAll("button");
                var first = focusable[0], last = focusable[focusable.length - 1];
                if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
                else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
            }
        });
        window.addEventListener("resize", function () { if (!viewer.hidden) { vtrack.scrollLeft = vcurrent * vtrack.clientWidth; } });

        setActive(0);
    }

    // mobile filter drawer
    var filters = document.querySelector(".mmh-filters");
    document.querySelectorAll("[data-filter-toggle]").forEach(function (btn) {
        btn.addEventListener("click", function () { filters && filters.classList.toggle("open"); });
    });

    // auto-submit sort dropdown
    document.querySelectorAll("[data-autosubmit]").forEach(function (el) {
        el.addEventListener("change", function () { el.form.submit(); });
    });

    // shop filters: leave empty fields out of the URL; on desktop apply a ticked filter at once
    // (in the mobile drawer the shopper picks several and taps Apply)
    var filterForm = document.getElementById("filter-form");
    if (filterForm) {
        filterForm.addEventListener("submit", function () {
            filterForm.querySelectorAll("input").forEach(function (f) {
                if (!f.value) { f.disabled = true; }
            });
        });
        filterForm.addEventListener("change", function (e) {
            if (e.target.matches("input[type=checkbox], input[type=radio]") &&
                    window.matchMedia("(min-width: 992px)").matches) {
                filterForm.requestSubmit();
            }
        });
        // fields disabled above stay disabled when the page is restored with the Back button
        window.addEventListener("pageshow", function () {
            filterForm.querySelectorAll("input:disabled").forEach(function (f) { f.disabled = false; });
        });
    }

    // product details: links to a tab (e.g. the rating line -> #reviews) open that tab
    function showTab(hash) {
        if (!hash || hash.length < 2 || !window.bootstrap) { return null; }
        var button = Array.prototype.find.call(document.querySelectorAll('[data-bs-toggle="tab"]'), function (b) {
            return b.getAttribute("data-bs-target") === hash;
        });
        if (button) { window.bootstrap.Tab.getOrCreateInstance(button).show(); }
        return button;
    }
    var openedTab = showTab(window.location.hash);
    if (openedTab) { openedTab.scrollIntoView({ block: "center" }); }
    document.addEventListener("click", function (e) {
        var link = e.target.closest && e.target.closest('a[href^="#"]');
        var button = link && showTab(link.getAttribute("href"));
        if (button) {
            e.preventDefault();
            button.scrollIntoView({ behavior: "smooth", block: "center" });
            history.replaceState(null, "", link.getAttribute("href"));
        }
    });

    // loading state + double-submit protection on important forms
    document.querySelectorAll("form[data-loading]").forEach(function (form) {
        form.addEventListener("submit", function (e) {
            if (form.dataset.submitted) { e.preventDefault(); return; }
            form.dataset.submitted = "1";
            var btn = e.submitter || form.querySelector("[type=submit]");
            if (btn) { btn.classList.add("is-loading"); }
        });
    });

    // confirmation prompts
    document.querySelectorAll("form[data-confirm]").forEach(function (form) {
        form.addEventListener("submit", function (e) {
            if (!window.confirm(form.getAttribute("data-confirm"))) { e.preventDefault(); }
        });
    });

    var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    // ---------------------------------------------------------------- home: hero carousel
    // The active dot's progress-bar animation is the timer: its animationend advances the
    // slide, so hover/focus/pause (CSS animation-play-state) pause the slideshow too.
    document.querySelectorAll("[data-hero]").forEach(function (hero) {
        var slides = Array.prototype.slice.call(hero.querySelectorAll(".mmh-hero-slide"));
        var dots = Array.prototype.slice.call(hero.querySelectorAll("[data-hero-go]"));
        var pauseBtn = hero.querySelector("[data-hero-pause]");
        var count = slides.length;
        var current = 0;
        if (count < 2) {
            var controls = hero.querySelector(".mmh-hero-controls");
            if (controls) { controls.hidden = true; }
            return;
        }
        if (reduceMotion) { hero.classList.add("no-autoplay"); }

        function show(index) {
            current = (index + count) % count;
            slides.forEach(function (slide, i) {
                var active = i === current;
                slide.classList.toggle("is-active", active);
                slide.setAttribute("aria-hidden", active ? "false" : "true");
                slide.inert = !active;
            });
            dots.forEach(function (dot, i) {
                dot.classList.toggle("is-active", i === current);
                dot.setAttribute("aria-selected", i === current ? "true" : "false");
            });
        }

        dots.forEach(function (dot, i) {
            dot.addEventListener("click", function () { show(i); });
            var bar = dot.querySelector("span");
            if (bar) {
                bar.addEventListener("animationend", function () {
                    if (dot.classList.contains("is-active")) { show(current + 1); }
                });
            }
        });
        hero.querySelectorAll("[data-hero-step]").forEach(function (btn) {
            btn.addEventListener("click", function () { show(current + parseInt(btn.getAttribute("data-hero-step"), 10)); });
        });
        if (pauseBtn) {
            if (reduceMotion) { pauseBtn.hidden = true; }
            pauseBtn.addEventListener("click", function () {
                var paused = hero.classList.toggle("is-paused");
                pauseBtn.setAttribute("aria-label", paused ? "Play slideshow" : "Pause slideshow");
                pauseBtn.querySelector("i").className = paused ? "far fa-play" : "far fa-pause";
            });
        }
        hero.addEventListener("keydown", function (e) {
            if (e.target.matches("input, textarea, select")) { return; }
            if (e.key === "ArrowLeft") { show(current - 1); }
            if (e.key === "ArrowRight") { show(current + 1); }
        });
        var startX = null, startY = 0;
        hero.addEventListener("touchstart", function (e) {
            startX = e.touches[0].clientX; startY = e.touches[0].clientY;
        }, { passive: true });
        hero.addEventListener("touchend", function (e) {
            if (startX === null) { return; }
            var dx = e.changedTouches[0].clientX - startX;
            var dy = e.changedTouches[0].clientY - startY;
            if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy) * 1.3) { show(current + (dx < 0 ? 1 : -1)); }
            startX = null;
        }, { passive: true });
        show(0);
    });

    // ---------------------------------------------------------------- home: category marquee
    // Keep a steady reading speed whatever the number/length of category names.
    var marqueeRows = document.querySelectorAll(".mmh-marquee-row");
    function sizeMarquees() {
        marqueeRows.forEach(function (row) {
            var group = row.querySelector(".mmh-marquee-group");
            var track = row.querySelector(".mmh-marquee-track");
            if (group && track) {
                var speed = row.classList.contains("is-reverse") ? 45 : 55; // px per second
                track.style.setProperty("--marquee-duration", Math.max(group.scrollWidth / speed, 12) + "s");
            }
        });
    }
    if (marqueeRows.length) {
        sizeMarquees();
        if (document.fonts && document.fonts.ready) { document.fonts.ready.then(sizeMarquees); }
        var marqueeTimer;
        window.addEventListener("resize", function () { clearTimeout(marqueeTimer); marqueeTimer = setTimeout(sizeMarquees, 200); });
    }

    // ---------------------------------------------------------------- home: packing video band
    document.querySelectorAll("[data-video-band]").forEach(function (band) {
        var video = band.querySelector("[data-video]");
        var toggle = band.querySelector("[data-video-toggle]");
        if (!video) { return; }
        var userPaused = reduceMotion;  // reduced motion: start paused, the visitor can press play
        function setIcon() {
            if (!toggle) { return; }
            var playing = !video.paused;
            toggle.setAttribute("aria-label", playing ? "Pause background video" : "Play background video");
            toggle.querySelector("i").className = playing ? "far fa-pause" : "far fa-play";
        }
        function tryPlay() {
            var p = video.play();
            if (p && p.catch) { p.catch(function () { setIcon(); }); }
        }
        video.addEventListener("play", setIcon);
        video.addEventListener("pause", setIcon);
        if (toggle) {
            toggle.addEventListener("click", function () {
                if (video.paused) { userPaused = false; tryPlay(); } else { userPaused = true; video.pause(); }
            });
        }
        if ("IntersectionObserver" in window) {
            new IntersectionObserver(function (entries) {
                entries.forEach(function (entry) {
                    if (entry.isIntersecting && !userPaused) { tryPlay(); } else if (!entry.isIntersecting) { video.pause(); }
                });
            }, { threshold: 0.15 }).observe(band);
        } else if (!userPaused) {
            tryPlay();
        }
        setIcon();
    });

    // checkout: show the new-address form only when "new address" is selected
    var addressRadios = document.querySelectorAll("input[name=address_id]");
    var newAddress = document.getElementById("new-address-fields");
    function syncAddress() {
        if (!newAddress) { return; }
        var selected = document.querySelector("input[name=address_id]:checked");
        var show = !selected || selected.value === "new";
        newAddress.style.display = show ? "" : "none";
        newAddress.querySelectorAll("[data-required]").forEach(function (f) { f.required = show; });
    }
    addressRadios.forEach(function (r) { r.addEventListener("change", syncAddress); });
    syncAddress();
})();

/* --------------------------------------------------------------------------
   Site-wide behaviour (replaces the old theme main.js + jQuery plugins)
   -------------------------------------------------------------------------- */
(function () {
    "use strict";
    var phone = window.matchMedia("(max-width: 767px)");

    // header search overlay: opens quickly, puts the cursor in the box, closes with Esc / the close button
    var lastFocus = null;
    function openSearch() {
        lastFocus = document.activeElement;
        document.body.classList.add("search-active");
        var input = document.querySelector(".search-popup input[name=q]");
        // focus straight away, inside the tap, so phones open the keyboard
        if (input) { input.focus({ preventScroll: true }); if (document.activeElement !== input) setTimeout(function () { input.focus(); }, 250); }
    }
    function closeSearch() {
        if (!document.body.classList.contains("search-active")) return;
        document.body.classList.remove("search-active");
        if (lastFocus && lastFocus.focus) lastFocus.focus();
    }
    document.querySelectorAll(".search-box-outer").forEach(function (b) { b.addEventListener("click", openSearch); });
    document.querySelectorAll(".close-search").forEach(function (b) { b.addEventListener("click", closeSearch); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape") closeSearch(); });

    // keep the promotional announcement only at the top of the page
    var header = document.querySelector(".mmh-header");
    var announcement = document.querySelector(".mmh-announce");
    if (header && announcement) {
        var syncAnnouncement = function () {
            var hidden = window.pageYOffset > 0;
            header.classList.toggle("mmh-announce-hidden", hidden);
            announcement.setAttribute("aria-hidden", String(hidden));
        };
        window.addEventListener("scroll", syncAnnouncement, { passive: true });
        syncAnnouncement();
    }

    // back to top
    var toTop = document.getElementById("scroll-top");
    if (toTop) {
        var floatingTheme = document.getElementById("mmh-floating-theme-toggle");
        var syncFloatingThemePosition = function () {
            if (!floatingTheme || !toTop.classList.contains("active")) return;
            var rect = toTop.getBoundingClientRect();
            if (window.innerWidth < 500) {
                floatingTheme.style.bottom = Math.round(window.innerHeight - rect.top + 10) + "px";
                floatingTheme.style.right = Math.round(window.innerWidth - rect.right) + "px";
            } else {
                floatingTheme.style.bottom = Math.round(window.innerHeight - rect.bottom +
                    (rect.height - floatingTheme.offsetHeight) / 2) + "px";
                floatingTheme.style.right = Math.round(window.innerWidth - rect.left + 10) + "px";
            }
        };
        var onScroll = function () {
            var active = window.pageYOffset > 400;
            toTop.classList.toggle("active", active);
            if (floatingTheme) {
                if (active) syncFloatingThemePosition();
                else {
                    floatingTheme.style.removeProperty("bottom");
                    floatingTheme.style.removeProperty("right");
                }
            }
        };
        toTop.addEventListener("transitionend", function (event) {
            if (event.propertyName === "bottom") syncFloatingThemePosition();
        });
        window.addEventListener("scroll", onScroll, { passive: true });
        window.addEventListener("resize", onScroll);
        onScroll();
        toTop.addEventListener("click", function (e) { e.preventDefault(); window.scrollTo({ top: 0, behavior: "smooth" }); });
    }
    var year = document.getElementById("date");
    if (year) year.textContent = new Date().getFullYear();

    // show / hide password
    document.querySelectorAll("main input[type=password]").forEach(function (input) {
        if (input.closest(".mmh-pass")) return;
        var wrap = document.createElement("div");
        wrap.className = "mmh-pass";
        input.parentNode.insertBefore(wrap, input);
        wrap.appendChild(input);
        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "mmh-pass-toggle";
        btn.setAttribute("aria-label", "Show password");
        btn.setAttribute("aria-pressed", "false");
        btn.innerHTML = '<i class="far fa-eye"></i>';
        btn.addEventListener("click", function () {
            var show = input.type === "password";
            input.type = show ? "text" : "password";
            btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
            btn.setAttribute("aria-pressed", String(show));
            btn.innerHTML = show ? '<i class="far fa-eye-slash"></i>' : '<i class="far fa-eye"></i>';
            input.focus();
        });
        wrap.appendChild(btn);
    });

    // cart: keep the shopper where they were after +/-, remove or gift-message updates
    var SCROLL_KEY = "mmh-keep-scroll";
    document.querySelectorAll("[data-keep-scroll] form").forEach(function (f) {
        f.addEventListener("submit", function () {
            try { sessionStorage.setItem(SCROLL_KEY, location.pathname + "|" + window.pageYOffset); } catch (e) { /* ignore */ }
        });
    });
    try {
        var saved = (sessionStorage.getItem(SCROLL_KEY) || "").split("|");
        if (saved[0] === location.pathname && saved[1]) {
            sessionStorage.removeItem(SCROLL_KEY);
            window.scrollTo(0, parseInt(saved[1], 10) || 0);
        }
    } catch (e) { /* ignore */ }

    // footer link groups fold away on phones
    var toggles = document.querySelectorAll(".mmh-foot-toggle");
    function syncFooter() {
        toggles.forEach(function (b) {
            var list = document.getElementById(b.getAttribute("aria-controls"));
            if (!list) return;
            var open = !phone.matches || b.getAttribute("data-open") === "1";
            b.setAttribute("aria-expanded", String(open));
            list.hidden = !open;
            b.disabled = !phone.matches;
        });
    }
    toggles.forEach(function (b) {
        b.addEventListener("click", function () {
            b.setAttribute("data-open", b.getAttribute("aria-expanded") === "true" ? "0" : "1");
            syncFooter();
        });
    });
    if (toggles.length) {
        syncFooter();
        if (phone.addEventListener) phone.addEventListener("change", syncFooter);
    }

    // account pages on phones: the menu is a scrolling tab bar - bring the current tab into view
    var activeTab = document.querySelector(".mmh-account-nav a.active");
    if (activeTab && phone.matches) {
        var nav = activeTab.parentNode;
        nav.scrollLeft = activeTab.offsetLeft - (nav.clientWidth - activeTab.offsetWidth) / 2;
    }

    // product page: slim buy bar once the main buttons scroll out of view
    var bar = document.getElementById("mmh-sticky-buy");
    var buyRow = document.querySelector(".mmh-buy-row");
    if (bar && buyRow) {
        // a scroll check (not IntersectionObserver): a fast fling can jump from below the buttons to above them
        var queued = false;
        var syncBar = function () {
            queued = false;
            var gone = buyRow.getBoundingClientRect().bottom < 0;
            bar.classList.toggle("show", gone);
            bar.setAttribute("aria-hidden", String(!gone));
            bar.querySelectorAll("button").forEach(function (b) { b.tabIndex = gone ? 0 : -1; });
            document.body.classList.toggle("mmh-has-sticky-buy", gone);
        };
        window.addEventListener("scroll", function () {
            if (!queued) { queued = true; requestAnimationFrame(syncBar); }
        }, { passive: true });
        syncBar();
        bar.querySelectorAll("[data-submit]").forEach(function (b) {
            b.addEventListener("click", function () {
                var form = buyRow.closest("form");
                var target = form && form.querySelector('[name="' + b.getAttribute("data-submit") + '"], [value="' +
                    b.getAttribute("data-submit") + '"]');
                if (target) target.click(); else if (form) form.requestSubmit ? form.requestSubmit() : form.submit();
            });
        });
    }
})();

/* ---------- dark / light theme toggle ---------- */
(function () {
    var root = document.documentElement;
    var meta = document.querySelector('meta[name="theme-color"]');
    var buttons = document.querySelectorAll(".mmh-theme-toggle");
    var sync = function () {
        var dark = root.getAttribute("data-theme") === "dark";
        buttons.forEach(function (b) {
            b.setAttribute("aria-pressed", String(dark));
            b.setAttribute("aria-label", dark ? "Switch to light mode" : "Switch to dark mode");
            var label = b.querySelector("[data-theme-toggle-label]");
            if (label) label.textContent = dark ? "Light mode" : "Dark mode";
        });
        if (meta) meta.setAttribute("content", dark ? "#2e252d" : "#ffffff");
    };
    var apply = function (theme, save) {
        root.classList.add("mmh-theme-anim");
        root.setAttribute("data-theme", theme);
        root.setAttribute("data-bs-theme", theme);
        if (save) { try { localStorage.setItem("mmh-theme", theme); } catch (e) {} }
        sync();
        setTimeout(function () { root.classList.remove("mmh-theme-anim"); }, 350);
    };
    buttons.forEach(function (b) {
        b.addEventListener("click", function () {
            apply(root.getAttribute("data-theme") === "dark" ? "light" : "dark", true);
        });
    });
    sync();
})();

/* apply autofocus right away (the browser can apply it late or skip it after a redirect) */
(function () {
    var el = document.querySelector("main [autofocus]");
    if (el && document.activeElement === document.body) el.focus({ preventScroll: true });
})();

/* ---------- sign-in tabs: Password / Email code ---------- */
(function () {
    var tabs = document.querySelector("[data-auth-tabs]");
    if (!tabs) return;
    var links = tabs.querySelectorAll("[data-tab]");
    var show = function (name, focus) {
        var from = document.querySelector('[role=tabpanel]:not([hidden]) input[type=email]');
        links.forEach(function (a) {
            var on = a.getAttribute("data-tab") === name;
            a.setAttribute("aria-selected", String(on));
            a.tabIndex = on ? 0 : -1;
            document.getElementById(a.getAttribute("aria-controls")).hidden = !on;
        });
        var panel = document.getElementById("panel-" + name);
        var to = panel.querySelector("input[type=email]");
        if (from && to && from !== to && from.value) to.value = from.value;   // carry the email across
        if (focus) (to && !to.value ? to : panel.querySelector("input:not([type=hidden]):not([type=email])") || to).focus();
        try { history.replaceState(null, "", a_url(name)); } catch (e) {}
    };
    var a_url = function (name) { return tabs.querySelector('[data-tab="' + name + '"]').getAttribute("href"); };
    links.forEach(function (a, i) {
        a.addEventListener("click", function (e) { e.preventDefault(); show(a.getAttribute("data-tab"), true); });
        a.addEventListener("keydown", function (e) {
            if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
            e.preventDefault();
            var next = links[(i + (e.key === "ArrowRight" ? 1 : links.length - 1)) % links.length];
            next.focus(); show(next.getAttribute("data-tab"), false);
        });
        a.tabIndex = a.getAttribute("aria-selected") === "true" ? 0 : -1;
    });
})();

/* ---------- verify page: one box per digit, timers, resend ---------- */
(function () {
    var form = document.querySelector("[data-otp-form]");
    if (!form) return;
    var holder = form.querySelector("[data-otp-boxes]");
    var real = form.querySelector(".mmh-otp-fallback");
    var submit = form.querySelector("[data-otp-submit]");
    var errorBox = form.querySelector(".mmh-otp-error");
    var length = parseInt(form.getAttribute("data-length"), 10) || 6;
    var boxes = [];
    var submitting = false;

    holder.classList.add("is-enhanced");
    real.tabIndex = -1;
    real.setAttribute("aria-hidden", "true");
    real.removeAttribute("autofocus");
    for (var i = 0; i < length; i++) {
        if (i === length / 2) { var gap = document.createElement("span"); gap.className = "mmh-otp-gap"; holder.appendChild(gap); }
        var b = document.createElement("input");
        b.type = "text"; b.inputMode = "numeric"; b.className = "mmh-otp-digit"; b.maxLength = length;  // maxLength>1 so paste/autofill can land whole
        b.autocomplete = i === 0 ? "one-time-code" : "off";
        b.setAttribute("aria-label", "Digit " + (i + 1) + " of " + length);
        if (real.getAttribute("aria-invalid")) b.setAttribute("aria-invalid", "true");
        holder.appendChild(b);
        boxes.push(b);
    }
    var code = function () { return boxes.map(function (x) { return x.value; }).join(""); };
    var sync = function () {
        real.value = code();
        boxes.forEach(function (x) { x.classList.toggle("filled", !!x.value); });
        if (real.value.length === length && !submitting) go();
    };
    var fill = function (start, digits) {
        for (var k = 0; k < digits.length && start + k < length; k++) boxes[start + k].value = digits[k];
        var next = Math.min(start + digits.length, length - 1);
        boxes[next].focus(); boxes[next].select();
        sync();
    };
    var go = function () {
        submitting = true;
        holder.classList.add("is-success");
        submit.classList.add("is-loading");
        submit.textContent = "Verifying…";
        setTimeout(function () { form.submit(); }, 180);
    };
    boxes.forEach(function (box, idx) {
        box.addEventListener("input", function () {
            var digits = box.value.replace(/\D/g, "");
            if (!digits) { box.value = ""; sync(); return; }
            if (digits.length === length) { fill(0, digits); return; }   // autofill / paste of the full code
            box.value = "";
            fill(idx, digits);
        });
        box.addEventListener("keydown", function (e) {
            if (e.key === "Backspace" && !box.value && idx > 0) { e.preventDefault(); boxes[idx - 1].value = ""; boxes[idx - 1].focus(); sync(); }
            else if (e.key === "ArrowLeft" && idx > 0) { e.preventDefault(); boxes[idx - 1].focus(); }
            else if (e.key === "ArrowRight" && idx < length - 1) { e.preventDefault(); boxes[idx + 1].focus(); }
            else if (e.key === "Enter") { e.preventDefault(); if (code().length === length) go(); }
        });
        box.addEventListener("focus", function () { box.select(); });
        box.addEventListener("paste", function (e) {
            var text = (e.clipboardData || window.clipboardData).getData("text").replace(/\D/g, "");
            if (!text) return;
            e.preventDefault();
            fill(text.length >= length ? 0 : idx, text.slice(0, length));
        });
    });
    form.addEventListener("submit", function (e) {
        if (submitting) return;
        if (code().length !== length) {
            e.preventDefault();
            showError("Enter all " + length + " digits of the code.");
            boxes[code().length].focus();
            return;
        }
        submitting = true;
        submit.classList.add("is-loading");
    });
    var showError = function (msg) {
        errorBox.querySelector("span").textContent = msg;
        errorBox.hidden = false;
        holder.classList.remove("shake"); void holder.offsetWidth; holder.classList.add("shake", "has-error");
    };
    if (!errorBox.hidden) {                 // wrong code: shake, clear, start again
        holder.classList.add("shake");
        boxes.forEach(function (x) { x.value = ""; });
    }
    boxes[0].focus();

    /* timers */
    var fmt = function (s) { return Math.floor(s / 60) + ":" + ("0" + (s % 60)).slice(-2); };
    var expiry = document.querySelector("[data-otp-expiry]");
    var resend = document.querySelector("[data-otp-resend]");
    var resendBtn = resend.querySelector("[data-resend-btn]");
    var wait = resend.querySelector("[data-wait]");
    var status = document.querySelector("[data-otp-status]");
    var expiresAt, resendAt, timer;
    var arm = function (expiresIn, resendIn) {
        expiresAt = Date.now() + expiresIn * 1000;
        resendAt = Date.now() + resendIn * 1000;
        clearInterval(timer); tick(); timer = setInterval(tick, 1000);
    };
    var tick = function () {
        var left = Math.max(0, Math.round((expiresAt - Date.now()) / 1000));
        var label = expiry.querySelector("[data-label]");
        if (left > 0) {
            label.innerHTML = 'Code expires in <b data-time>' + fmt(left) + "</b>";
            expiry.classList.toggle("is-low", left <= 60);
            expiry.classList.remove("is-expired");
        } else {
            label.textContent = "Code expired - request a new one";
            expiry.classList.add("is-expired");
        }
        var r = Math.max(0, Math.round((resendAt - Date.now()) / 1000));
        resendBtn.disabled = r > 0;
        wait.hidden = r === 0;
        if (r > 0) wait.querySelector("[data-time]").textContent = fmt(r);
    };
    arm(parseInt(expiry.getAttribute("data-seconds"), 10) || 0, parseInt(resend.getAttribute("data-seconds"), 10) || 0);

    resend.addEventListener("submit", function (e) {
        e.preventDefault();
        if (resendBtn.disabled) return;
        resendBtn.disabled = true;
        resendBtn.textContent = "Sending…";
        fetch(resend.action, { method: "POST", body: new FormData(resend), headers: { "X-Requested-With": "XMLHttpRequest" }, credentials: "same-origin" })
            .then(function (r) { return r.json(); })
            .then(function (d) {
                resendBtn.textContent = "Resend code";
                status.hidden = false;
                status.classList.toggle("is-error", !d.ok);
                status.textContent = d.ok ? "A new code is on its way - check your inbox." : d.error;
                if (d.ok) {
                    errorBox.hidden = true;
                    holder.classList.remove("has-error", "shake");
                    boxes.forEach(function (x) { x.value = ""; x.removeAttribute("aria-invalid"); });
                    sync(); boxes[0].focus();
                }
                arm(d.expires_in || 0, d.resend_in || 0);
            })
            .catch(function () {
                resendBtn.textContent = "Resend code";
                resendBtn.disabled = false;
                status.hidden = false; status.classList.add("is-error");
                status.textContent = "Couldn't reach the server. Check your connection and try again.";
            });
    });
})();

/* Sign Out links send a POST (sign-out isn't possible from a plain link on another site) */
document.addEventListener('click', function (e) {
    var link = e.target.closest && e.target.closest('a[href="/logout"]');
    var form = document.getElementById('mmh-logout-form');
    if (!link || !form || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    form.submit();
});

/* Coupons: apply / remove / tap-to-apply without reloading (keeps typed checkout details) */
(function () {
    function csrf() {
        var el = document.querySelector('input[name=csrfmiddlewaretoken]');
        return el ? el.value : '';
    }
    function send(box, data) {
        var body = new FormData();
        body.append('csrfmiddlewaretoken', csrf());
        body.append('page', box.dataset.page || 'cart');
        Object.keys(data).forEach(function (k) { body.append(k, data[k]); });
        box.classList.add('is-busy');
        return fetch('/coupon/apply', { method: 'POST', body: body, credentials: 'same-origin',
                                        headers: { 'X-Requested-With': 'XMLHttpRequest' } })
            .then(function (r) { return r.json(); })
            .then(function (res) {
                document.querySelectorAll('[data-cart-totals]').forEach(function (el) { el.innerHTML = res.totals; });
                document.querySelectorAll('[data-coupon-box]').forEach(function (el) { el.innerHTML = res.coupons; });
                document.querySelectorAll('[data-grand-total]').forEach(function (el) { el.textContent = res.grand_total; });
                document.querySelectorAll('[data-grand-total-short]').forEach(function (el) { el.textContent = res.grand_total_short; });
                var mini = document.querySelector('[data-coupon-mini]');
                if (mini) {
                    var row = document.querySelector('[data-cart-totals] .mmh-coupon-row span:last-child');
                    mini.hidden = !row;
                    if (row) mini.querySelector('[data-coupon-mini-amount]').textContent = row.textContent.replace(/[^\d.,]/g, '').replace(/\.\d+$/, '');
                }
                var fresh = document.querySelector('[data-coupon-box]') || box;
                var msg = fresh.querySelector('[data-coupon-msg]');
                if (msg && !(res.ok && data.action === 'apply' && fresh.querySelector('.mmh-coupon-applied'))) {
                    msg.hidden = false;
                    msg.className = 'mmh-coupon-msg ' + (res.ok ? 'is-ok' : 'is-error');
                    msg.textContent = res.message;
                } else if (res.ok && fresh.querySelector('.mmh-coupon-applied')) {
                    fresh.querySelector('.mmh-coupon-applied').classList.add('is-new');
                }
                if (!res.ok) {
                    var input = fresh.querySelector('[data-coupon-input]');
                    if (input) { input.value = data.code || ''; input.focus(); input.select(); }
                }
            })
            .catch(function () { window.location.reload(); })
            .finally(function () { box.classList.remove('is-busy'); });
    }
    document.addEventListener('click', function (e) {
        var btn = e.target.closest && e.target.closest('[data-coupon-apply],[data-coupon-remove],[data-coupon-pick]');
        if (!btn) return;
        var box = btn.closest('[data-coupon-box]');
        if (!box) return;
        e.preventDefault();
        if (btn.hasAttribute('data-coupon-remove')) return send(box, { action: 'remove' });
        if (btn.hasAttribute('data-coupon-pick')) return send(box, { action: 'apply', code: btn.dataset.couponPick });
        var input = box.querySelector('[data-coupon-input]');
        var code = input ? input.value.trim() : '';
        if (!code) { if (input) input.focus(); return; }
        send(box, { action: 'apply', code: code });
    });
    document.addEventListener('keydown', function (e) {
        if (e.key !== 'Enter' || !e.target.matches || !e.target.matches('[data-coupon-input]')) return;
        e.preventDefault();  // never submit the checkout form from the coupon box
        var box = e.target.closest('[data-coupon-box]');
        if (box && e.target.value.trim()) send(box, { action: 'apply', code: e.target.value.trim() });
    });
})();
