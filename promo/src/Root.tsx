import { CalculateMetadataFunction, Composition, staticFile } from "remotion";
import { Spot, SpotProps } from "./Spot";
import { FPS, S } from "./timeline";

/** la musica si attiva da sola se esiste public/music.mp3 */
const withMusic: CalculateMetadataFunction<SpotProps> = async ({ props }) => {
  let music = false;
  try {
    const r = await fetch(staticFile("music.mp3"), { method: "HEAD" });
    music = r.ok && (r.headers.get("content-type") ?? "").startsWith("audio");
  } catch {
    music = false;
  }
  return { props: { ...props, music } };
};

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition id="spot-16x9" component={Spot} durationInFrames={S.total} fps={FPS} width={1920} height={1080}
        defaultProps={{ layout: "wide", music: false, phoneTheme: "light" }} calculateMetadata={withMusic} />
      <Composition id="spot-9x16" component={Spot} durationInFrames={S.total} fps={FPS} width={1080} height={1920}
        defaultProps={{ layout: "tall", music: false, phoneTheme: "light" }} calculateMetadata={withMusic} />
    </>
  );
};
