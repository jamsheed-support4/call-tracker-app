import type { IconType } from "react-icons";
import {
  LiaAngleDownSolid,
  LiaAngleLeftSolid,
  LiaDownloadSolid,
  LiaHeartbeatSolid,
  LiaKeySolid,
  LiaPauseSolid,
  LiaPhoneSolid,
  LiaPlaySolid,
  LiaSearchSolid,
  LiaSignOutAltSolid,
  LiaTimesSolid,
  LiaUsersSolid,
} from "react-icons/lia";

// The kit draws every icon from Line Awesome, so the whole app pulls from the
// `lia` set through this one map — pages name an icon, never an import.
const ICONS = {
  calls: LiaPhoneSolid,
  agents: LiaUsersSolid,
  health: LiaHeartbeatSolid,
  search: LiaSearchSolid,
  download: LiaDownloadSolid,
  play: LiaPlaySolid,
  pause: LiaPauseSolid,
  back: LiaAngleLeftSolid,
  chevronDown: LiaAngleDownSolid,
  key: LiaKeySolid,
  signOut: LiaSignOutAltSolid,
  close: LiaTimesSolid,
} satisfies Record<string, IconType>;

export type IconName = keyof typeof ICONS;

// The three sizes the kit uses: 22px in the sidebar, 18px on icon tiles,
// 16px on the small top-bar buttons.
const SIZES = { sm: 16, md: 18, lg: 22 } as const;

export default function Icon({
  name,
  size = "md",
  className,
}: {
  name: IconName;
  size?: keyof typeof SIZES;
  className?: string;
}) {
  const Glyph = ICONS[name];
  return <Glyph size={SIZES[size]} className={className} aria-hidden="true" />;
}
