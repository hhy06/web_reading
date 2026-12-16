/* Web 阅读器：PDF.js 连续滚动 / EPUB.js 分页 */
(function () {
  "use strict";

  var dataEl = document.getElementById("reader-data");
  if (!dataEl) return;

  var data;
  try {
    data = JSON.parse(dataEl.textContent);
  } catch (error) {
    return;
  }

  var viewer = document.getElementById("viewer");
  var overlay = document.getElementById("overlay");
  var overlayText = document.getElementById("overlay-text");
  var retryButton = document.getElementById("retry");
  var prevButton = document.getElementById("prev");
  var nextButton = document.getElementById("next");
  var pageInput = document.getElementById("page-input");
  var pageTotal = document.getElementById("page-total");
  var percentEl = document.getElementById("percent");
  var tocButton = document.getElementById("toc-btn");
  var tocPanel = document.getElementById("toc-panel");
  var tocList = document.getElementById("toc-list");
  var tocClose = document.getElementById("toc-close");
  var tocBackdrop = document.getElementById("toc-backdrop");
  var fontTools = document.querySelector(".font-tools");
  var fontMinus = document.getElementById("font-minus");
  var fontPlus = document.getElementById("font-plus");
  var zoomInButton = document.getElementById("zoom-in");
  var zoomOutButton = document.getElementById("zoom-out");

  var progress = createProgress(data);

  if (retryButton) {
    retryButton.addEventListener("click", function () {
      window.location.reload();
    });
  }

  function setOverlay(text) {
    overlay.classList.remove("is-hidden", "is-error");
    overlayText.textContent = text;
    retryButton.hidden = true;
  }

  function hideOverlay() {
    overlay.classList.add("is-hidden");
  }

  function showError(error) {
    var message = (error && error.message) || String(error || "未知错误");
    if (error && error.name === "PasswordException") {
      message = "这个 PDF 有密码，暂不支持。";
    }
    overlay.classList.remove("is-hidden");
    overlay.classList.add("is-error");
    overlayText.textContent = "打开失败：" + message;
    retryButton.hidden = false;
  }

  function isTyping(event) {
    var tag = event.target && event.target.tagName;
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" ||
      tag === "BUTTON";
  }

  function clamp(value, low, high) {
    return Math.min(Math.max(value, low), high);
  }

  /* 隐私模式或受限环境里 localStorage 会直接抛错，这里包一层 */
  var store = {
    get: function (key) {
      try {
        return window.localStorage.getItem(key);
      } catch (error) {
        return null;
      }
    },
    set: function (key, value) {
      try {
        window.localStorage.setItem(key, value);
      } catch (error) {
        /* 存不了就算了，不影响阅读 */
      }
    }
  };

  function createProgress(bookData) {
    var latest = bookData.progress || {};
    var timer = null;
    var pending = null;

    function post(payload) {
      try {
        var request = fetch(bookData.progressUrl, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          keepalive: true
        });
        if (request && request.catch) request.catch(function () {});
      } catch (error) {
        /* 进度保存失败不影响阅读 */
      }
    }

    return {
      initial: latest,
      save: function (patch) {
        latest = Object.assign({}, latest, patch);
        pending = {
          book: bookData.book,
          kind: bookData.kind,
          page: latest.page || 0,
          total: latest.total || 0,
          percent: latest.percent || 0,
          locator: latest.locator || ""
        };
        if (timer) clearTimeout(timer);
        timer = setTimeout(function () {
          timer = null;
          if (pending) {
            post(pending);
            pending = null;
          }
        }, 700);
      },
      flush: function () {
        if (timer) {
          clearTimeout(timer);
          timer = null;
        }
        if (pending) {
          post(pending);
          pending = null;
        }
      }
    };
  }

  window.addEventListener("pagehide", function () { progress.flush(); });
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) progress.flush();
  });

  if (data.kind === "pdf") {
    startPdf(data).catch(showError);
  } else {
    startEpub(data).catch(showError);
  }

  /* -------------------------------------------------------------- PDF */

  function startPdf(bookData) {
    setOverlay("正在加载 PDF…");
    if (typeof pdfjsLib === "undefined") {
      return Promise.reject(new Error("PDF.js 没有加载成功"));
    }
    pdfjsLib.GlobalWorkerOptions.workerSrc = "/static/vendor/pdf.worker.min.js";
    var loadingTask = pdfjsLib.getDocument({
      url: bookData.fileUrl,
      cMapUrl: "/static/vendor/cmaps/",
      cMapPacked: true,
      standardFontDataUrl: "/static/vendor/standard_fonts/"
    });
    return loadingTask.promise.then(function (doc) {
      return setupPdf(doc, bookData);
    });
  }

  function setupPdf(doc, bookData) {
    var scroll = document.getElementById("pdf-scroll");
    var total = doc.numPages;
    var initial = bookData.progress || {};
    var current = clamp(parseInt(initial.page, 10) || 1, 1, total);
    var pageEls = [];
    var renderQueue = Promise.resolve();
    var zoom = clamp(parseFloat(store.get("webread.pdfZoom")) || 1, 1, 3);
    if (zoom > 1) scroll.classList.add("is-zoomed");

    pageTotal.textContent = String(total);
    pageInput.max = String(total);
    pageInput.value = String(current);

    function cssWidth() {
      var width = scroll.clientWidth - 24;
      if (width < 160) width = Math.max(120, scroll.clientWidth - 8);
      return Math.round(Math.min(Math.min(width, 1200) * zoom, 2400));
    }

    function renderPage(number) {
      var el = pageEls[number - 1];
      if (!el) return Promise.resolve();
      var width = cssWidth();
      if (width < 40) return Promise.resolve();
      if (el.dataset.rendered === "1" && el.dataset.rw === String(width)) {
        return Promise.resolve();
      }
      if (el._task) {
        try { el._task.cancel(); } catch (error) { /* ignore */ }
        el._task = null;
      }
      return doc.getPage(number).then(function (page) {
        var base = page.getViewport({ scale: 1 });
        var scale = width / base.width;
        var ratio = width > 1600 ? 1 : Math.min(window.devicePixelRatio || 1, 2);
        var viewport = page.getViewport({ scale: scale * ratio });
        var canvas = el.querySelector("canvas");
        if (!canvas) {
          canvas = document.createElement("canvas");
          canvas.className = "pdf-canvas";
          el.appendChild(canvas);
        }
        el.style.width = width + "px";
        el.style.aspectRatio = base.width + " / " + base.height;
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        canvas.style.width = width + "px";
        canvas.style.height = "auto";
        var context = canvas.getContext("2d", { alpha: false });
        context.setTransform(1, 0, 0, 1, 0, 0);
        context.fillStyle = "#ffffff";
        context.fillRect(0, 0, canvas.width, canvas.height);
        var task = page.render({ canvasContext: context, viewport: viewport });
        el._task = task;
        return task.promise.then(function () {
          el._task = null;
          el.dataset.rendered = "1";
          el.dataset.rw = String(width);
          el.classList.add("is-rendered");
        }).catch(function (error) {
          el._task = null;
          if (error && error.name === "RenderingCancelledException") return;
          throw error;
        });
      });
    }

    function queueRender(number) {
      renderQueue = renderQueue.then(function () {
        return renderPage(number);
      }).catch(function (error) {
        if (error && error.name !== "RenderingCancelledException") {
          console.error(error);
        }
      });
      return renderQueue;
    }

    function scrollToPage(number, smooth) {
      var el = pageEls[number - 1];
      if (!el) return;
      var top = Math.max(0, el.offsetTop - 4);
      if (smooth && scroll.scrollTo) {
        scroll.scrollTo({ top: top, behavior: "smooth" });
      } else {
        scroll.scrollTop = top;
      }
    }

    function findCurrentPage() {
      var top = scroll.scrollTop + 8;
      var low = 0;
      var high = pageEls.length - 1;
      var found = 0;
      while (low <= high) {
        var middle = (low + high) >> 1;
        if (pageEls[middle].offsetTop <= top) {
          found = middle;
          low = middle + 1;
        } else {
          high = middle - 1;
        }
      }
      return found + 1;
    }

    function saveCurrent() {
      progress.save({
        page: current,
        total: total,
        percent: total ? (current * 100.0 / total) : 0,
        locator: String(current)
      });
    }

    function updatePageUi() {
      if (document.activeElement !== pageInput) {
        pageInput.value = String(current);
      }
    }

    function goTo(number) {
      current = clamp(number, 1, total);
      scrollToPage(current, true);
      updatePageUi();
      saveCurrent();
      queueRender(current);
    }

    function onScroll() {
      var page = findCurrentPage();
      if (page !== current) {
        current = page;
        updatePageUi();
        saveCurrent();
      }
    }

    var scrollTick = false;
    scroll.addEventListener("scroll", function () {
      if (scrollTick) return;
      scrollTick = true;
      window.requestAnimationFrame(function () {
        scrollTick = false;
        onScroll();
      });
    }, { passive: true });

    /* 先按第一页的比例生成占位块，滚到哪儿再渲染哪儿 */
    return doc.getPage(1).then(function (firstPage) {
      var first = firstPage.getViewport({ scale: 1 });
      var fragment = document.createDocumentFragment();
      for (var index = 1; index <= total; index++) {
        var el = document.createElement("div");
        el.className = "pdf-page";
        el.dataset.page = String(index);
        el.style.aspectRatio = first.width + " / " + first.height;
        var label = document.createElement("span");
        label.className = "pdf-page-num";
        label.textContent = String(index);
        el.appendChild(label);
        fragment.appendChild(el);
        pageEls.push(el);
      }
      scroll.appendChild(fragment);

      var observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          queueRender(parseInt(entry.target.dataset.page, 10));
        });
      }, { root: scroll, rootMargin: "150% 0px", threshold: 0 });
      pageEls.forEach(function (el) { observer.observe(el); });

      scrollToPage(current);
      updatePageUi();

      var resizeTimer = null;
      window.addEventListener("resize", function () {
        if (resizeTimer) clearTimeout(resizeTimer);
        resizeTimer = setTimeout(refreshRendered, 250);
      });

      function refreshRendered() {
        var width = String(cssWidth());
        pageEls.forEach(function (el) {
          if (el.dataset.rendered === "1" && el.dataset.rw !== width) {
            el.dataset.rendered = "0";
          }
        });
        queueRender(current);
        if (current < total) queueRender(current + 1);
        if (current > 1) queueRender(current - 1);
      }

      function setZoom(value) {
        var next = clamp(Math.round(value * 4) / 4, 1, 3);
        if (next === zoom) return;
        zoom = next;
        store.set("webread.pdfZoom", String(zoom));
        scroll.classList.toggle("is-zoomed", zoom > 1);
        refreshRendered();
        scrollToPage(current);
      }

      if (zoomInButton) {
        zoomInButton.addEventListener("click", function () { setZoom(zoom + 0.25); });
      }
      if (zoomOutButton) {
        zoomOutButton.addEventListener("click", function () { setZoom(zoom - 0.25); });
      }

      prevButton.addEventListener("click", function () { goTo(current - 1); });
      nextButton.addEventListener("click", function () { goTo(current + 1); });

      function commitPageInput() {
        var number = parseInt(pageInput.value, 10);
        if (isNaN(number)) number = current;
        goTo(number);
      }
      pageInput.addEventListener("change", commitPageInput);
      pageInput.addEventListener("keydown", function (event) {
        if (event.key === "Enter") {
          event.preventDefault();
          commitPageInput();
          pageInput.blur();
        }
      });

      document.addEventListener("keydown", function (event) {
        if (isTyping(event)) return;
        if (event.key === "ArrowRight" || event.key === "PageDown" ||
            event.key === " ") {
          event.preventDefault();
          goTo(current + 1);
        } else if (event.key === "ArrowLeft" || event.key === "PageUp") {
          event.preventDefault();
          goTo(current - 1);
        } else if (event.key === "Home") {
          event.preventDefault();
          goTo(1);
        } else if (event.key === "End") {
          event.preventDefault();
          goTo(total);
        }
      });

      return queueRender(current).then(function () {
        // 首次渲染后页面高度可能和占位块略有差别，再对齐一次
        scrollToPage(current);
        updatePageUi();
        hideOverlay();
      });
    });
  }

  /* -------------------------------------------------------------- EPUB */

  function startEpub(bookData) {
    setOverlay("正在准备 EPUB…");
    return fetch(bookData.prepareUrl, {
      headers: { "Accept": "application/json" }
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (body) {
        if (!response.ok || !body.ok) {
          throw new Error(body.error || ("准备失败（HTTP " + response.status + "）"));
        }
        return body;
      });
    }).then(function (prepared) {
      setOverlay("正在打开…");
      return openEpub(prepared.url, bookData);
    });
  }

  function openEpub(url, bookData) {
    if (typeof ePub === "undefined") {
      return Promise.reject(new Error("EPUB.js 没有加载成功"));
    }
    setOverlay("正在下载 EPUB…");
    return fetch(url).then(function (response) {
      if (!response.ok) {
        throw new Error("读取 EPUB 失败（HTTP " + response.status + "）");
      }
      return response.arrayBuffer();
    }).then(function (buffer) {
      return openEpubBuffer(buffer, bookData);
    });
  }

  function openEpubBuffer(buffer, bookData) {
    var view = document.getElementById("epub-view");
    var book = ePub(buffer);
    var rendition = book.renderTo(view, {
      width: "100%",
      height: "100%",
      flow: "paginated",
      spread: "none"
    });

    var initial = bookData.progress || {};
    var state = {
      cfi: initial.locator || "",
      percent: parseFloat(initial.percent) || 0
    };
    var locationsReady = false;

    var fontSize = parseInt(store.get("webread.fontSize") || "", 10);
    if (!(fontSize >= 50 && fontSize <= 260)) {
      fontSize = clamp(parseInt(bookData.fontSize, 10) || 100, 50, 260);
    }

    var style = window.getComputedStyle(document.documentElement);
    var pageBg = (style.getPropertyValue("--page-bg") || "").trim() || "#f3efe6";
    var pageFg = (style.getPropertyValue("--page-fg") || "").trim() || "#1b1b1b";

    rendition.themes.default({
      "html": {
        "background": pageBg + " !important"
      },
      "body": {
        "background": pageBg + " !important",
        "color": pageFg,
        "padding": "0 !important",
        "margin": "0 !important"
      },
      "a": { "color": "#1a5fb4" },
      "img": { "max-width": "100% !important", "height": "auto !important" }
    });
    rendition.themes.fontSize(fontSize + "%");

    if (percentEl) {
      percentEl.textContent = Math.round(state.percent) + "%";
    }
    if (fontTools) fontTools.hidden = false;
    if (fontMinus) {
      fontMinus.addEventListener("click", function () { setFontSize(fontSize - 10); });
    }
    if (fontPlus) {
      fontPlus.addEventListener("click", function () { setFontSize(fontSize + 10); });
    }

    function setFontSize(value) {
      fontSize = clamp(Math.round(value), 60, 240);
      store.set("webread.fontSize", String(fontSize));
      rendition.themes.fontSize(fontSize + "%");
    }

    function turn(direction) {
      var result;
      try {
        result = direction < 0 ? rendition.prev() : rendition.next();
      } catch (error) {
        return;
      }
      if (result && result.catch) result.catch(function () {});
    }

    function updatePercentLabel() {
      if (percentEl) {
        percentEl.textContent = Math.round(state.percent) + "%";
      }
    }

    function applyLocation(location) {
      if (location && location.start) {
        if (location.start.cfi) state.cfi = location.start.cfi;
        var direct = location.start.percentage;
        if (typeof direct === "number" && isFinite(direct)) {
          state.percent = clamp(direct * 100, 0, 100);
          updatePercentLabel();
          return;
        }
      }
      if (!locationsReady || !state.cfi) return;
      try {
        var value = book.locations.percentageFromCfi(state.cfi);
        if (typeof value === "number" && isFinite(value)) {
          state.percent = clamp(value * 100, 0, 100);
          updatePercentLabel();
        }
      } catch (error) {
        /* 位置映射失败时保留旧百分比 */
      }
    }

    function refreshFromCurrent() {
      var current;
      try {
        current = rendition.currentLocation();
      } catch (error) {
        return;
      }
      if (current && typeof current.then === "function") {
        current.then(function (location) {
          applyLocation(location);
        }).catch(function () {});
      } else if (current) {
        applyLocation(current);
      }
    }

    function onKey(event) {
      if (event.defaultPrevented) return;
      if (event.key === "ArrowRight" || event.key === "PageDown" ||
          event.key === " ") {
        event.preventDefault();
        turn(1);
      } else if (event.key === "ArrowLeft" || event.key === "PageUp") {
        event.preventDefault();
        turn(-1);
      }
    }

    rendition.hooks.content.register(function (contents) {
      var doc = contents.document;
      if (!doc) return;
      if (!doc.querySelector('meta[name="viewport"]')) {
        var meta = doc.createElement("meta");
        meta.setAttribute("name", "viewport");
        meta.setAttribute("content", "width=device-width, initial-scale=1");
        if (doc.head) doc.head.appendChild(meta);
      }
      doc.addEventListener("keydown", onKey);
      var startX = null;
      var startY = null;
      doc.addEventListener("touchstart", function (event) {
        var touch = event.changedTouches && event.changedTouches[0];
        if (touch) {
          startX = touch.screenX;
          startY = touch.screenY;
        }
      }, { passive: true });
      doc.addEventListener("touchend", function (event) {
        if (startX === null) return;
        var touch = event.changedTouches && event.changedTouches[0];
        if (touch) {
          var deltaX = touch.screenX - startX;
          var deltaY = touch.screenY - startY;
          if (Math.abs(deltaX) > 40 && Math.abs(deltaX) > Math.abs(deltaY)) {
            turn(deltaX < 0 ? 1 : -1);
          }
        }
        startX = null;
        startY = null;
      }, { passive: true });
    });

    rendition.on("relocated", function (location) {
      applyLocation(location);
      if (!state.cfi) return;
      progress.save({
        page: 0,
        total: 0,
        percent: state.percent,
        locator: state.cfi
      });
    });

    prevButton.addEventListener("click", function () { turn(-1); });
    nextButton.addEventListener("click", function () { turn(1); });
    document.addEventListener("keydown", onKey);

    var resizeTimer = null;
    window.addEventListener("resize", function () {
      if (resizeTimer) clearTimeout(resizeTimer);
      resizeTimer = setTimeout(function () {
        try { rendition.resize(); } catch (error) { /* ignore */ }
      }, 300);
    });

    function closeToc() {
      tocPanel.hidden = true;
      tocBackdrop.hidden = true;
    }

    if (tocButton) {
      tocButton.addEventListener("click", function () {
        var open = tocPanel.hidden;
        tocPanel.hidden = !open;
        tocBackdrop.hidden = !open;
      });
    }
    if (tocClose) tocClose.addEventListener("click", closeToc);
    if (tocBackdrop) tocBackdrop.addEventListener("click", closeToc);
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && tocPanel && !tocPanel.hidden) {
        closeToc();
      }
    });

    function renderToc(navigation) {
      var items = (navigation && navigation.toc) || [];
      if (!items.length || !tocList) return;
      tocList.textContent = "";
      var count = 0;
      function add(entries, depth) {
        entries.forEach(function (item) {
          if (!item || !item.href) return;
          var link = document.createElement("a");
          link.href = "#";
          link.className = "depth-" + Math.min(depth, 2);
          var label = item.label ? String(item.label).replace(/\s+/g, " ").trim() : "";
          link.textContent = label || item.href;
          link.addEventListener("click", function (event) {
            event.preventDefault();
            closeToc();
            try {
              var result = rendition.display(item.href);
              if (result && result.catch) result.catch(function () {});
            } catch (error) {
              /* ignore */
            }
          });
          tocList.appendChild(link);
          count += 1;
          if (item.subitems && item.subitems.length) {
            add(item.subitems, depth + 1);
          }
        });
      }
      add(items, 0);
      if (count && tocButton) tocButton.hidden = false;
    }

    return book.ready.then(function () {
      var shown = state.cfi ? rendition.display(state.cfi) : rendition.display();
      return Promise.resolve(shown).catch(function () {
        state.cfi = "";
        return rendition.display();
      });
    }).then(function () {
      hideOverlay();
      refreshFromCurrent();

      book.locations.generate(150).then(function () {
        locationsReady = true;
        refreshFromCurrent();
        setTimeout(function () {
          refreshFromCurrent();
          progress.save({
            page: 0,
            total: 0,
            percent: state.percent,
            locator: state.cfi
          });
        }, 300);
      }).catch(function () {
        /* 位置表生成失败时只是没有百分比，不影响阅读 */
      });

      return book.loaded.navigation;
    }).then(function (navigation) {
      renderToc(navigation);
    });
  }
})();
