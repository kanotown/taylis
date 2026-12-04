/**
 * M223: the picture of an embed provider's kind (apps/shared/embed-providers.json `icon`), drawn by the app — nothing
 * is fetched for it. A module of its own: the phones' bundled editor draws it too (without the app's EmbedCard).
 */
import { FileText, Film, MapPin, PenTool, Presentation, Sheet } from "lucide-react";
import type { ReactNode } from "react";

import type { EmbedIcon } from "./embedProvidersData";

export function embedIcon(icon: EmbedIcon, size: number, className?: string): ReactNode {
  const props = { size, className, "aria-hidden": true as const };
  switch (icon) {
    case "video":
      return <Film {...props} />;
    case "map":
      return <MapPin {...props} />;
    case "document":
      return <FileText {...props} />;
    case "slides":
      return <Presentation {...props} />;
    case "sheet":
      return <Sheet {...props} />;
    case "design":
      return <PenTool {...props} />;
  }
}
