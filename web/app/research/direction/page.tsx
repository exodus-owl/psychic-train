import { DirectionStates } from "@/components/research/DirectionStates";
import { FreshnessStrip } from "@/components/screener/FreshnessStrip";
import styles from "@/components/research/DirectionStates.module.css";

export const metadata = { title: "Compass history" };

export default function ResearchDirectionPage() {
  return <main className={styles.page}>
    <header><h1>Compass history</h1></header>
    <FreshnessStrip domain="direction" />
    <DirectionStates />
  </main>;
}
