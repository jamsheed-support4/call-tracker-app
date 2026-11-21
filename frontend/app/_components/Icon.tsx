import type { IconType } from "react-icons";
import {
  LiaAngleDownSolid,
  LiaAngleLeftSolid,
  LiaBellSolid,
  LiaCalendarSolid,
  LiaCheckSolid,
  LiaCogSolid,
  LiaCopySolid,
  LiaDownloadSolid,
  LiaEditSolid,
  LiaEyeSolid,
  LiaHeartbeatSolid,
  LiaKeySolid,
  LiaMoonSolid,
  LiaPauseSolid,
  LiaPhoneSlashSolid,
  LiaPhoneSolid,
  LiaPlaySolid,
  LiaRedoAltSolid,
  LiaSearchSolid,
  LiaSunSolid,
  LiaSignOutAltSolid,
  LiaThLargeSolid,
  LiaTimesSolid,
  LiaToggleOffSolid,
  LiaToggleOnSolid,
  LiaTrashAltSolid,
  LiaUsersSolid,
  LiaWhatsapp,
} from "react-icons/lia";

// The kit draws every icon from Line Awesome, so the whole app pulls from the
// `lia` set through this one map — pages name an icon, never an import.
const ICONS = {
  dashboard: LiaThLargeSolid,
  calls: LiaPhoneSolid,
  missed: LiaPhoneSlashSolid,
  agents: LiaUsersSolid,
  health: LiaHeartbeatSolid,
  search: LiaSearchSolid,
  calendar: LiaCalendarSolid,
  settings: LiaCogSolid,
  check: LiaCheckSolid,
  download: LiaDownloadSolid,
  play: LiaPlaySolid,
  pause: LiaPauseSolid,
  back: LiaAngleLeftSolid,
  chevronDown: LiaAngleDownSolid,
  key: LiaKeySolid,
  sun: LiaSunSolid,
  moon: LiaMoonSolid,
  signOut: LiaSignOutAltSolid,
  close: LiaTimesSolid,
  view: LiaEyeSolid,
  edit: LiaEditSolid,
  toggleOn: LiaToggleOnSolid,
  toggleOff: LiaToggleOffSolid,
  trash: LiaTrashAltSolid,
  copy: LiaCopySolid,
  regenerate: LiaRedoAltSolid,
  whatsapp: LiaWhatsapp,
  bell: LiaBellSolid,
  group: LiaUsersSolid,
} satisfies Record<string, IconType>;

export type IconName = keyof typeof ICONS;

// The sizes the kit uses: 22px in the sidebar, 18px on icon tiles, 16px on
// the small top-bar buttons, 14px inline with small (12px) text.
const SIZES = { xs: 14, sm: 16, md: 18, lg: 22 } as const;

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
