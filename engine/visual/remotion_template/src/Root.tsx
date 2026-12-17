import React from 'react';
import {Composition} from 'remotion';
import {SceneView, SceneProps, defaultProps} from './Scene';

// One composition; engine/visual/motion.py passes the scene spec as --props and the real size / fps / length in it.
export const Root: React.FC = () => (
  <Composition
    id="Scene"
    component={SceneView as React.FC<any>}
    width={1080}
    height={1920}
    fps={30}
    durationInFrames={150}
    defaultProps={defaultProps}
    calculateMetadata={({props: raw}) => {
      const props = raw as unknown as SceneProps;
      return {
      durationInFrames: Math.max(2, props.durationInFrames),
        fps: props.fps,
        width: props.width,
        height: props.height,
      };
    }}
  />
);
