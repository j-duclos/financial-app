import React, { memo } from "react";
import { View } from "react-native";
import FontAwesome from "@expo/vector-icons/FontAwesome";
import { useTheme } from "@/theme";
import {
  STATUS_ICON_LABELS,
  type TransactionStatusIcon,
} from "@/lib/transactionStatus";

const ICON_NAMES: Record<TransactionStatusIcon, React.ComponentProps<typeof FontAwesome>["name"]> =
  {
    reconciled: "check-circle",
    manual: "pencil",
    rule: "calendar",
    plaid: "download",
    transfer: "exchange",
    forecast: "clock-o",
  };

type Props = {
  icons: TransactionStatusIcon[];
};

export const TransactionStatusIcons = memo(function TransactionStatusIcons({ icons }: Props) {
  const theme = useTheme();
  if (icons.length === 0) return null;

  const colorFor = (kind: TransactionStatusIcon): string => {
    if (kind === "reconciled") return theme.colors.moneyPositive;
    if (kind === "plaid") return theme.colors.tint;
    if (kind === "rule" || kind === "forecast") return theme.colors.warning;
    if (kind === "transfer") return theme.colors.tint;
    return theme.colors.textMuted;
  };

  return (
    <View
      style={{ flexDirection: "row", alignItems: "center", gap: 4, flexShrink: 0 }}
      accessibilityRole="text"
      accessibilityLabel={icons.map((kind) => STATUS_ICON_LABELS[kind]).join(", ")}
    >
      {icons.map((kind) => (
        <FontAwesome
          key={kind}
          name={ICON_NAMES[kind]}
          size={11}
          color={colorFor(kind)}
        />
      ))}
    </View>
  );
});
