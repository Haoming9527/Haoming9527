import { profileBanner } from "../../board.js";
import { BANNER_STYLES, BRANCH, PROFILE_BANNERS, RAW } from "../../config.js";
import { h } from "../../lib/dom.js";
import { state } from "../../state.js";
import { ui } from "../hooks.js";

export function panel() {
  const { exchange, style } = profileBanner(state.config);
  const previews = PROFILE_BANNERS.map(() => h("img", { alt: "" }));
  function preview(selectedStyle) {
    const key = BANNER_STYLES.find(({ value }) => value === selectedStyle)?.value ?? "pixel";
    PROFILE_BANNERS.forEach((banner, i) => {
      previews[i].src = `${RAW}/${BRANCH}/assets/banners/${banner[key]}`;
    });
  }
  preview(style);
  const styles = BANNER_STYLES.map(({ value, label }) =>
    h("label", {}, h("input", { type: "radio", name: "profile_banner_style", value, checked: value === style,
      onchange: () => { state.config.profile_banner_style = value; preview(value); ui.edited(); } }), label));
  const choices = PROFILE_BANNERS.map(({ value, label, location }, i) =>
    h("label", {},
      previews[i],
      h("span", { class: "banner-caption" },
        h("input", { type: "radio", name: "profile_banner", value, checked: value === exchange,
          onchange: () => { state.config.profile_banner = value; ui.edited(); } }),
        h("strong", {}, label), h("span", { class: "hint" }, location))));
  return [
    h("div", { class: "panel-head banner-head" },
      h("h2", {}, "Profile banner"),
      h("div", { class: "banner-style", role: "radiogroup", "aria-label": "Banner style" }, styles)),
    h("div", { class: "banner-options", role: "radiogroup", "aria-label": "Exchange" }, choices),
  ];
}
