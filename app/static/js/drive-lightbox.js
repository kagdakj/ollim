/**
 * 드라이브 이미지 뷰어.
 *
 * 예전에는 목록에서 사진을 누르면 원본이 새 탭으로 열렸다. 사진 한 장 보려고 탭을 열고
 * 닫기를 반복해야 했고, 옆 사진으로 넘어가려면 목록으로 돌아가야 했다.
 * 여기서는 같은 화면 위에 띄우고 좌우로 넘긴다.
 */
(function () {
  "use strict";

  var overlay = null;
  var el = {};
  var items = [];
  var index = 0;

  function build() {
    if (overlay) return;

    overlay = document.createElement("div");
    overlay.className = "fixed inset-0 z-[60] hidden items-center justify-center bg-black/90";
    overlay.innerHTML =
      '<button type="button" class="absolute right-4 top-4 z-10 rounded-full bg-white/10 p-2 text-white hover:bg-white/20" data-role="close" aria-label="닫기">' +
      '  <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 6 6 18M6 6l12 12"/></svg>' +
      "</button>" +
      '<button type="button" class="absolute left-2 z-10 rounded-full bg-white/10 p-2.5 text-white hover:bg-white/20 sm:left-4" data-role="prev" aria-label="이전">' +
      '  <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m15 18-6-6 6-6"/></svg>' +
      "</button>" +
      '<button type="button" class="absolute right-2 z-10 rounded-full bg-white/10 p-2.5 text-white hover:bg-white/20 sm:right-4" data-role="next" aria-label="다음">' +
      '  <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m9 18 6-6-6-6"/></svg>' +
      "</button>" +
      '<div class="flex h-full w-full flex-col items-center justify-center px-4 py-14" data-role="stage">' +
      '  <img class="hidden max-h-full max-w-full object-contain" data-role="image" alt="">' +
      '  <video class="hidden max-h-full max-w-full" controls playsinline data-role="video"></video>' +
      "</div>" +
      '<div class="absolute inset-x-0 bottom-0 flex items-center justify-between gap-3 bg-gradient-to-t from-black/70 to-transparent px-5 py-4 text-white">' +
      '  <span class="min-w-0 truncate text-sm" data-role="name"></span>' +
      '  <div class="flex shrink-0 items-center gap-3">' +
      '    <span class="text-xs text-white/60 tabular-nums" data-role="counter"></span>' +
      '    <a class="rounded-lg border border-white/30 px-3 py-1.5 text-xs font-medium hover:bg-white/10" data-role="download">다운로드</a>' +
      "  </div>" +
      "</div>";
    document.body.appendChild(overlay);

    overlay.querySelectorAll("[data-role]").forEach(function (node) {
      el[node.getAttribute("data-role")] = node;
    });

    el.close.addEventListener("click", close);
    el.prev.addEventListener("click", function () { step(-1); });
    el.next.addEventListener("click", function () { step(1); });
    // 사진 바깥(어두운 배경)을 누르면 닫는다. 사진 자체를 누른 건 무시.
    el.stage.addEventListener("click", function (event) {
      if (event.target === el.stage) close();
    });

    bindSwipe();
  }

  function bindSwipe() {
    var startX = 0;
    var startY = 0;
    overlay.addEventListener("touchstart", function (event) {
      startX = event.changedTouches[0].clientX;
      startY = event.changedTouches[0].clientY;
    }, { passive: true });
    overlay.addEventListener("touchend", function (event) {
      var dx = event.changedTouches[0].clientX - startX;
      var dy = event.changedTouches[0].clientY - startY;
      // 세로로 더 많이 움직였으면 스크롤 의도로 보고 무시한다.
      if (Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy)) step(dx < 0 ? 1 : -1);
    }, { passive: true });
  }

  function collect() {
    items = Array.prototype.slice.call(document.querySelectorAll("[data-lightbox]")).map(function (node) {
      return {
        node: node,
        src: node.getAttribute("data-lightbox"),
        name: node.getAttribute("data-lightbox-name") || "",
        download: node.getAttribute("data-lightbox-download") || node.getAttribute("data-lightbox"),
        video: node.getAttribute("data-lightbox-type") === "video",
      };
    });
  }

  function render() {
    var item = items[index];
    if (!item) return;

    el.image.classList.toggle("hidden", item.video);
    el.video.classList.toggle("hidden", !item.video);

    if (item.video) {
      el.image.removeAttribute("src");
      el.video.src = item.src;
    } else {
      el.video.pause();
      el.video.removeAttribute("src");
      el.image.src = item.src;
      el.image.alt = item.name;
    }

    el.name.textContent = item.name;
    el.counter.textContent = items.length > 1 ? index + 1 + " / " + items.length : "";
    el.download.href = item.download;

    var many = items.length > 1;
    el.prev.classList.toggle("hidden", !many);
    el.next.classList.toggle("hidden", !many);
  }

  function step(delta) {
    if (!items.length) return;
    index = (index + delta + items.length) % items.length;
    render();
  }

  function close() {
    if (!overlay) return;
    overlay.classList.add("hidden");
    overlay.classList.remove("flex");
    el.video.pause();
    document.body.style.overflow = "";
  }

  function openFrom(node) {
    build();
    collect();
    var found = items.findIndex(function (item) { return item.node === node; });
    index = found >= 0 ? found : 0;
    render();
    overlay.classList.remove("hidden");
    overlay.classList.add("flex");
    // 뷰어가 떠 있는 동안 뒤쪽 목록이 같이 스크롤되면 어지럽다.
    document.body.style.overflow = "hidden";
  }

  document.addEventListener("keydown", function (event) {
    if (!overlay || overlay.classList.contains("hidden")) return;
    if (event.key === "Escape") close();
    else if (event.key === "ArrowLeft") step(-1);
    else if (event.key === "ArrowRight") step(1);
  });

  window.OllimLightbox = { openFrom: openFrom, close: close };
})();
