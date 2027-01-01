import { clamp, smoothstep } from "./motion";

export type Decision = "none" | "approved" | "denied";
export type Mode = "plan" | "build";

export interface Segment {
  id: string;
  start: number;
  end: number;
  caption: string;
}

/** Shared by the 3D scene, the captions and the Tier C fallback. */
export const SEGMENTS: Segment[] = [
  { id: "question", start: 0, end: 0.06, caption: "A question goes in." },
  { id: "flip", start: 0.06, end: 0.11, caption: "It becomes SQL. Nothing has run." },
  { id: "parse", start: 0.11, end: 0.16, caption: "The statement is parsed." },
  { id: "classify", start: 0.16, end: 0.21, caption: "It reads data." },
  { id: "policy", start: 0.21, end: 0.26, caption: "Policy is applied." },
  { id: "approval-open", start: 0.26, end: 0.31, caption: "This read did not stop for approval." },
  { id: "execute", start: 0.31, end: 0.38, caption: "The database answers." },
  { id: "verify", start: 0.38, end: 0.45, caption: "The result is checked." },
  { id: "audit", start: 0.45, end: 0.52, caption: "Recorded." },
  { id: "return", start: 0.52, end: 0.58, caption: "Now a program that changes rows." },
  { id: "parse-2", start: 0.58, end: 0.64, caption: "Parsed." },
  { id: "classify-2", start: 0.64, end: 0.7, caption: "Risk: programmable execution." },
  { id: "policy-2", start: 0.7, end: 0.76, caption: "This one needs you." },
  { id: "halt", start: 0.76, end: 0.9, caption: "It waits." },
  { id: "resolve", start: 0.9, end: 1.0, caption: "No answer means nothing runs." },
];

export function segmentIndexAt(p: number): number {
  const q = clamp(p);
  for (let i = 0; i < SEGMENTS.length; i++) {
    if (q < SEGMENTS[i].end) return i;
  }
  return SEGMENTS.length - 1;
}

export function captionFor(p: number, decision: Decision, mode: Mode): string {
  const i = segmentIndexAt(p);
  const id = SEGMENTS[i].id;
  if (mode === "plan") {
    if (id === "policy-2") return "Plan applies a read-only policy.";
    if (id === "halt" || id === "resolve") return "Refused by read-only policy. Nothing ran.";
  }
  if (id === "resolve") {
    if (decision === "denied") return "Denied. Nothing ran.";
    if (decision === "approved") return "Approved by you. Then verified and recorded.";
    return "No answer means nothing runs.";
  }
  if (id === "halt" && decision === "denied") return "Denied. Nothing ran.";
  if (id === "halt" && decision === "approved") return "Approved by you. Scroll on.";
  return SEGMENTS[i].caption;
}

export const GATE_NAMES = ["parse", "classify", "policy", "approval", "execute", "verify", "audit"] as const;
export const GATE_COUNT = GATE_NAMES.length;
export const gateZ = (i: number) => -6 * i;

export type GateStatus = "idle" | "active" | "passed" | "pink";
export type PacketColor = "blue" | "amber" | "mint";

export interface PacketState {
  visible: boolean;
  z: number;
  flip: number;
  color: PacketColor;
}

export interface SceneState {
  /** packets[0] carries question A, packets[1] carries the PL/SQL block */
  packets: [PacketState, PacketState];
  gates: GateStatus[];
  approvalParted: boolean;
  shardsActive: boolean;
  /** z the camera follows */
  followZ: number;
  /** 0 follow camera, 1 final overview */
  overview: number;
  halted: boolean;
  refused: boolean;
}

type KF = [number, number][];
function kf(p: number, pts: KF): number {
  if (p <= pts[0][0]) return pts[0][1];
  for (let i = 0; i < pts.length - 1; i++) {
    const [a, za] = pts[i];
    const [b, zb] = pts[i + 1];
    if (p < b) {
      const t = smoothstep(a, b, p);
      return za + (zb - za) * t;
    }
  }
  return pts[pts.length - 1][1];
}

const P1: KF = [
  [0, 5],
  [0.06, 4.2],
  [0.11, 2.6],
  [0.135, 0],
  [0.185, -6],
  [0.235, -12],
  [0.285, -18],
  [0.345, -24],
  [0.415, -30],
  [0.485, -36],
  [0.52, -36],
];
const P2_BUILD: KF = [
  [0.52, 6],
  [0.58, 3.2],
  [0.61, 0],
  [0.67, -6],
  [0.73, -12],
  [0.81, -17.35],
  [0.84, -17.23],
];
const P2_PLAN: KF = [
  [0.52, 6],
  [0.58, 3.2],
  [0.61, 0],
  [0.67, -6],
  [0.72, -11.3],
  [0.76, -11.18],
];
const P2_APPROVED: KF = [
  [0.9, -17.23],
  [0.93, -24],
  [0.965, -30],
  [1.0, -36],
];

export function sceneState(pIn: number, decision: Decision, mode: Mode): SceneState {
  const p = clamp(pIn);
  const second = p >= 0.52;
  const refused = mode === "plan" && p >= 0.72;
  const halted = mode === "build" && p >= 0.76;
  const approved = halted && decision === "approved";
  const denied = halted && decision === "denied";

  const z1 = kf(Math.min(p, 0.52), P1);
  let z2 = 6;
  if (second) {
    if (mode === "plan") z2 = kf(p, P2_PLAN);
    else if (approved && p >= 0.9) z2 = kf(p, P2_APPROVED);
    else z2 = kf(p, P2_BUILD);
  }

  let c2: PacketColor = "blue";
  if (approved && z2 <= -34.6) c2 = "mint";
  else if (p >= 0.64) c2 = "amber";

  const activeZ = second ? z2 : z1;
  const gates: GateStatus[] = [];
  for (let i = 0; i < GATE_COUNT; i++) {
    const dz = activeZ - gateZ(i);
    gates.push(Math.abs(dz) <= 2.5 ? "active" : dz < -2.5 ? "passed" : "idle");
  }
  if (second && p < 0.58) gates.fill("idle");
  if (refused) gates[2] = "pink";
  if (halted && decision !== "approved") gates[3] = "pink";

  return {
    packets: [
      { visible: p < 0.62, z: z1, flip: smoothstep(0.06, 0.11, p), color: p >= 0.45 ? "mint" : "blue" },
      { visible: second && !denied, z: z2, flip: 1, color: c2 },
    ],
    gates,
    approvalParted: approved,
    shardsActive: denied,
    followZ: activeZ,
    overview: smoothstep(0.9, 0.97, p),
    halted: halted && decision === "none",
    refused,
  };
}

export const GATE_DESCRIPTIONS: { name: string; text: string }[] = [
  { name: "Parse", text: "The statement is parsed against the active dialect." },
  { name: "Classify", text: "UNSQL works out whether it reads data, changes data or runs a program." },
  { name: "Policy", text: "Your policy and the active workflow, Plan or Build, are applied." },
  { name: "Approval", text: "Actions your policy marks as needing approval wait here for a human decision." },
  { name: "Execute", text: "The statement runs against the database." },
  { name: "Verify", text: "The result, or the state of the target, is checked." },
  { name: "Audit", text: "The decision and the observed outcome are recorded." },
];
