import type {ShowBible} from "@contentos/contracts";
import React from "react";
import {type CalculateMetadataFunction, Composition} from "remotion";
import bible from "../../../shows/placeholder-show/show_bible.json";
import {framesFor} from "./timing";
import type {VideoProps} from "./types";
import {validate} from "./validate";
import {Video} from "./Video";

const calculateMetadata: CalculateMetadataFunction<VideoProps> = ({props}) => {
  validate(props);
  const {fps, width, height, scenes} = props.manifest;
  return {fps, width, height, durationInFrames: scenes.reduce((n, s) => n + framesFor(s, fps), 0)};
};

const preview = (width: number, height: number): VideoProps => ({
  bible: bible as ShowBible,
  manifest: {
    schema_version: 1,
    video_id: "00000000-0000-0000-0000-000000000000",
    revision: 0,
    kind: height > width ? "derivative_short" : "long_form",
    show_id: bible.show.id,
    show_bible_version: 1,
    fps: 30,
    width,
    height,
    scenes: [{scene_no: 1, composition_id: "ColdOpen", start_s: 0, end_s: 4, narration: "", props: {title: "Preview"}}],
  },
});

const LongForm: React.FC<VideoProps> = (props) => <Video {...props} />;
const Short: React.FC<VideoProps> = (props) => <Video {...props} captions />;

export const Root: React.FC = () => (
  <>
    <Composition id="LongForm" component={LongForm} calculateMetadata={calculateMetadata} defaultProps={preview(1920, 1080)} width={1920} height={1080} fps={30} durationInFrames={120} />
    <Composition id="Short" component={Short} calculateMetadata={calculateMetadata} defaultProps={preview(1080, 1920)} width={1080} height={1920} fps={30} durationInFrames={120} />
  </>
);
