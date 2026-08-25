/* 영상 미리보기(포스터) 만들기.
 *
 * 문제: 게시물에 영상을 올리면 프로필/둘러보기 그리드와 피드 플레이어가 "아무것도 없는 검은 칸"
 * 으로 보였다. <video> 는 브라우저가 첫 프레임을 그려줄 의무가 없고, 특히 모바일에서는
 * preload 를 아껴서 정말 아무것도 안 그린다.
 *
 * 해결: 프레임 추출을 브라우저가 한다. <video> -> <canvas> -> WebP 한 장을 만들어
 * (1) 지금 화면에 바로 꽂고, (2) 내 영상이면 서버 캐시에도 올려둔다.
 * 그 다음부터는 누가 보든 서버에 있는 작은 이미지 한 장만 받으면 된다.
 * 서버에 ffmpeg 이 없어도 되고, 캐시가 지워져도 다음에 본 사람이 다시 채워 넣는다.
 *
 * 마크업 규약 (템플릿 쪽):
 *   <img  data-video-poster data-video-src="..." data-poster-src="..." [data-poster-upload="..."]>
 *   <video data-video-poster data-video-src="..." data-poster-src="..." [data-poster-upload="..."]>
 *   data-poster-upload 는 그 파일의 주인에게만 렌더링된다 (남의 썸네일을 바꿔치기하지 못하도록).
 */
(function () {
  "use strict";

  // 동시에 영상 메타데이터를 여는 개수. 그리드 한 화면에 20칸이 있어도 한꺼번에
  // 20개를 열면 모바일 회선이 통째로 막힌다.
  var MAX_CONCURRENT = 2;
  var MAX_SIDE = 512;

  var queue = [];
  var running = 0;
  var seen = new WeakSet();

  function pump() {
    while (running < MAX_CONCURRENT && queue.length) {
      var job = queue.shift();
      running += 1;
      job(function () {
        running -= 1;
        pump();
      });
    }
  }

  function apply(el, src) {
    if (el.tagName === "VIDEO") el.poster = src;
    else el.src = src;
    el.classList.add("has-poster");
    // 컨테이너가 "미리보기 없음" 상태 표시를 끄도록 알려준다.
    var box = el.closest("[data-video-box]");
    if (box) box.classList.add("has-poster");
  }

  function upload(url, blob) {
    if (!url || !blob) return;
    var token = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
    var body = new FormData();
    body.append("poster", blob, "poster.webp");
    fetch(url, {
      method: "POST",
      headers: { "X-Requested-With": "fetch", "X-CSRFToken": token },
      body: body,
    }).catch(function () {});
  }

  /* 실제 프레임 추출. done() 을 반드시 한 번만 부른다 (안 부르면 큐가 멈춘다). */
  function capture(el, done) {
    var videoSrc = el.getAttribute("data-video-src");
    if (!videoSrc) return done();

    var finished = false;
    function finish() {
      if (finished) return;
      finished = true;
      window.clearTimeout(timer);
      probe.removeAttribute("src");
      try {
        probe.load();
      } catch (e) {}
      done();
    }

    // 화면에 붙어 있는 <video> 자체를 건드리면 사용자가 재생 중일 때 위치가 튄다.
    // 항상 보이지 않는 사본을 따로 연다.
    var probe = document.createElement("video");
    probe.muted = true;
    probe.defaultMuted = true;
    probe.playsInline = true;
    probe.preload = "metadata";
    probe.setAttribute("muted", "");
    probe.setAttribute("playsinline", "");

    // 메타데이터/시크가 영영 안 오는 경우(코덱 미지원 등)를 대비한 탈출구.
    var timer = window.setTimeout(finish, 12000);

    probe.addEventListener("error", finish);

    probe.addEventListener("loadedmetadata", function () {
      // 0초 프레임은 검은 화면인 영상이 많다. 아주 살짝 뒤로 간다.
      var t = Math.min(0.5, (probe.duration || 1) / 4);
      if (!isFinite(t) || t <= 0) t = 0;
      try {
        probe.currentTime = t;
      } catch (e) {
        draw();
      }
    });

    probe.addEventListener("seeked", draw);

    function draw() {
      if (finished) return;
      var w = probe.videoWidth;
      var h = probe.videoHeight;
      if (!w || !h) return finish();

      var scale = Math.min(1, MAX_SIDE / Math.max(w, h));
      var canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(w * scale));
      canvas.height = Math.max(1, Math.round(h * scale));

      try {
        canvas.getContext("2d").drawImage(probe, 0, 0, canvas.width, canvas.height);
        apply(el, canvas.toDataURL("image/webp", 0.8));
        if (canvas.toBlob) {
          canvas.toBlob(
            function (blob) {
              upload(el.getAttribute("data-poster-upload"), blob);
            },
            "image/webp",
            0.8
          );
        }
      } catch (e) {
        // 다른 출처의 영상이면 캔버스가 오염되어 여기서 막힌다. 미리보기 없이 넘어간다.
      }
      finish();
    }

    probe.src = videoSrc;
    try {
      probe.load();
    } catch (e) {
      finish();
    }
  }

  /* 서버에 이미 포스터가 있으면 그걸 쓰고, 없을 때(404)만 직접 만든다. */
  function start(el) {
    var posterSrc = el.getAttribute("data-poster-src");
    if (!posterSrc) {
      queue.push(function (done) {
        capture(el, done);
      });
      pump();
      return;
    }

    var probe = new Image();
    probe.onload = function () {
      apply(el, posterSrc);
    };
    probe.onerror = function () {
      queue.push(function (done) {
        capture(el, done);
      });
      pump();
    };
    probe.src = posterSrc;
  }

  function observe(root) {
    var targets = (root || document).querySelectorAll("[data-video-poster]");
    if (!targets.length) return;

    if (!("IntersectionObserver" in window)) {
      Array.prototype.forEach.call(targets, function (el) {
        if (!seen.has(el)) {
          seen.add(el);
          start(el);
        }
      });
      return;
    }

    var io = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          io.unobserve(entry.target);
          if (seen.has(entry.target)) return;
          seen.add(entry.target);
          start(entry.target);
        });
      },
      { rootMargin: "200px" }
    );

    Array.prototype.forEach.call(targets, function (el) {
      if (!seen.has(el)) io.observe(el);
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    observe(document);
  });
  // htmx 로 갈아끼운 조각에도 적용한다.
  document.body && document.addEventListener("htmx:afterSwap", function (e) {
    observe(e.target);
  });
})();
