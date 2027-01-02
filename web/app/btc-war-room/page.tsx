"use client";

import { EpochSyncProvider } from "@/components/quant/EpochSyncProvider";
import { WarRoom } from "@/components/war-room/WarRoom";
import "./war-room.css";

export default function BtcWarRoomPage() {
  return (
    <EpochSyncProvider>
      <WarRoom />
    </EpochSyncProvider>
  );
}
