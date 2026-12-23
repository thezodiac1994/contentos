import React from "react";
import {AbsoluteFill, Sequence, useVideoConfig} from "remotion";
import {ShortCaptionTrack} from "./captions";
import {makeTheme, ThemeContext} from "./layout";
import {Background, SCENES, Transition} from "./scenes";
import {framesFor} from "./timing";
import type {Scene, SupportedId, VideoProps} from "./types";

export const SceneView: React.FC<{scene: Scene}> = ({scene}) => {
  const Component = SCENES[scene.composition_id as SupportedId] as React.FC<Scene["props"]>;
  return <Component {...scene.props} />;
};

/** Both templates: the 9:16 one is the same scenes re-laid out, plus word-timed captions. */
export const Video: React.FC<VideoProps & {captions?: boolean}> = ({bible, manifest, captions}) => {
  const {width, height, fps} = useVideoConfig();
  let from = 0;
  return (
    <ThemeContext.Provider value={makeTheme(bible, width, height)}>
      <Background />
      <AbsoluteFill style={{color: bible.palette.text}}>
        {manifest.scenes.map((scene, i) => {
          const durationInFrames = framesFor(scene, fps);
          const start = from;
          from += durationInFrames;
          return (
            <Sequence key={scene.scene_no} from={start} durationInFrames={durationInFrames}>
              <SceneView scene={scene} />
              {captions ? <ShortCaptionTrack scene={scene} /> : null}
              {i > 0 ? <Transition /> : null}
            </Sequence>
          );
        })}
      </AbsoluteFill>
    </ThemeContext.Provider>
  );
};
