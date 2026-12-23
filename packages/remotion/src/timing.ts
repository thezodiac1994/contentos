import type {Scene} from "./types";

export const SCENE_PAD_S = 0.4;
export const LEAD_IN_S = 0.15;

/** Must match scene_frames() in workers/contentos/media/models.py. */
export const sceneFrames = (voiceDurationS: number, fps: number): number =>
  Math.ceil((LEAD_IN_S + voiceDurationS + SCENE_PAD_S) * fps - 1e-6);

/** Audio sets the length; start_s/end_s are only used for a scene with no voice. */
export const framesFor = (scene: Scene, fps: number): number =>
  scene.voice ? sceneFrames(scene.voice.duration_s, fps) : Math.round((scene.end_s - scene.start_s) * fps);
