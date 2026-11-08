// The light build has the same API as the full one, minus features FrameFlow doesn't use
// (subtitle and alternate-audio renditions, DRM). Its package export ships no types.
declare module "hls.js/light" {
  export * from "hls.js";
  export { default } from "hls.js";
}
