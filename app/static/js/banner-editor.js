/* 배너 편집기 (프로필 / 커뮤니티 공용).
 *
 * 배너는 예전엔 단색뿐이었고, 사진을 걸 수 있게 되어도 "사진마다 어울리는 높이"가 달라서
 * 저장 -> 확인 -> 되돌아오기를 반복하게 된다. 그래서 저장을 누르기 전에도 지금 고른 사진과
 * 비율/보여줄 높이가 그대로 보이도록 미리보기를 붙인다.
 *
 * 폼 쪽 규약:
 *   hidden banner_action ("" | "upload" | "pick"), hidden banner_remove ("" | "1"),
 *   file  banner_upload, select banner_file_id, range banner_ratio / banner_focus_y
 */
function bannerEditor(initial) {
  return {
    src: initial.src || "",
    ratio: initial.ratio,
    focus: initial.focus,
    picks: initial.picks || {},
    action: "",
    removeFlag: "",

    ratioLabel() {
      return Number(this.ratio).toFixed(1) + " : 1";
    },

    _release() {
      // createObjectURL 로 만든 주소는 직접 놓아주지 않으면 파일이 메모리에 계속 붙어 있는다.
      if (this.src && this.src.indexOf("blob:") === 0) URL.revokeObjectURL(this.src);
    },

    pickFile(event) {
      const file = event.target.files && event.target.files[0];
      if (!file) return;
      // 아직 업로드 전이라 서버에 주소가 없다. 브라우저가 들고 있는 파일을 그대로 미리 본다.
      this._release();
      this.src = URL.createObjectURL(file);
      this.action = "upload";
      this.removeFlag = "";
    },

    pickFromDrive(event) {
      const id = event.target.value;
      if (!id) return;
      this._release();
      this.src = this.picks[id] || "";
      this.action = "pick";
      this.removeFlag = "";
    },

    clear() {
      this._release();
      this.src = "";
      this.action = "";
      this.removeFlag = "1";
    },
  };
}
