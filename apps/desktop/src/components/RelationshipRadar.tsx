import type { CharacterState } from "../api/character";

const AXES: { key: keyof CharacterState; label: string }[] = [
  { key: "trust", label: "信任" },
  { key: "attachment", label: "依恋" },
  { key: "familiarity", label: "熟悉" },
  { key: "significance", label: "重视" },
  { key: "boundary_comfort", label: "边界舒适" },
  { key: "loss", label: "失落" },
];

const CX = 130;
const CY = 116;
const RADIUS = 70;

function point(index: number, value: number): [number, number] {
  const angle = ((-90 + index * 60) * Math.PI) / 180;
  return [CX + Math.cos(angle) * RADIUS * value, CY + Math.sin(angle) * RADIUS * value];
}

function polygon(value: number): string {
  return AXES.map((_axis, index) =>
    point(index, value)
      .map((n) => n.toFixed(1))
      .join(","),
  ).join(" ");
}

/** 六维关系雷达图：只读 PersonModel 的真实值，无数据时由外层显示占位。 */
export default function RelationshipRadar({ state }: { state: CharacterState }) {
  const dataPoints = AXES.map((axis, index) => point(index, state[axis.key]));
  const aria = AXES.map((axis) => `${axis.label} ${state[axis.key].toFixed(2)}`).join("，");
  return (
    <svg
      viewBox="0 0 260 236"
      role="img"
      aria-label={`六维关系雷达图：${aria}`}
      className="h-auto w-full"
    >
      {[0.25, 0.5, 0.75, 1].map((value) => (
        <polygon
          key={value}
          points={polygon(value)}
          fill="none"
          stroke="rgba(255,255,255,0.10)"
          strokeWidth={0.8}
        />
      ))}
      {AXES.map((axis, index) => {
        const [x, y] = point(index, 1);
        return (
          <line
            key={axis.key}
            x1={CX}
            y1={CY}
            x2={x}
            y2={y}
            stroke="rgba(255,255,255,0.10)"
            strokeWidth={0.8}
          />
        );
      })}
      <polygon
        points={dataPoints.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ")}
        fill="rgba(233,180,114,0.20)"
        stroke="#e9b472"
        strokeWidth={1.8}
        strokeLinejoin="round"
      />
      {dataPoints.map(([x, y], index) => (
        <circle key={AXES[index].key} cx={x} cy={y} r={2.6} fill="#f4d6a6" />
      ))}
      {AXES.map((axis, index) => {
        const angle = ((-90 + index * 60) * Math.PI) / 180;
        const lx = CX + Math.cos(angle) * (RADIUS + 22);
        const ly = CY + Math.sin(angle) * (RADIUS + 22);
        const anchor = lx > CX + 6 ? "start" : lx < CX - 6 ? "end" : "middle";
        return (
          <text key={axis.key} x={lx} y={ly + 3} textAnchor={anchor} fontSize={10} fill="#b9b7af">
            {axis.label}
          </text>
        );
      })}
    </svg>
  );
}
