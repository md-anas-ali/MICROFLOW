import React from 'react';
import { Composition } from 'remotion';
import { SceneComposition } from './SceneComposition';
import { Explainer3D } from './three3d/Explainer3D';

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="Explainer3D"
        component={Explainer3D}
        durationInFrames={300}
        fps={30}
        width={1080}
        height={1920}
        defaultProps={{
          sceneData: {},
        }}
      />
      <Composition
        id="SceneComposition"
        component={SceneComposition}
        durationInFrames={300}
        fps={30}
        width={1080}
        height={1920}
        defaultProps={{
          scenes: [],
        }}
      />
    </>
  );
};
