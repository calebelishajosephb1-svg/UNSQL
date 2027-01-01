import { useFrame, useThree } from "@react-three/fiber";
import { useEffect, useMemo, useRef } from "react";
import * as THREE from "three";
import { gated, scenarios } from "@/content/scenarios";
import { mulberry32, clamp } from "@/lib/motion";
import { progress, useSite } from "@/lib/store";
import { tokenize } from "@/lib/sqlHighlight";
import { GATE_COUNT, GATE_NAMES, gateZ, sceneState, type GateStatus, type PacketColor, type SceneState } from "@/lib/timeline";
import type { Tier } from "@/lib/capability";
import { frame, pointer } from "./CanvasHost";

const BAR_COLOR: Record<GateStatus, string> = { idle: "#25364c", active: "#79afff", passed: "#3a5a8c", pink: "#f4a6ad" };
const LABEL_COLOR: Record<GateStatus, string> = { idle: "#8195ae", active: "#79afff", passed: "#6a86b0", pink: "#f4a6ad" };
const PACKET_COLOR: Record<PacketColor, string> = { blue: "#79afff", amber: "#f2c179", mint: "#8fd1ae" };
const STATE_NUM: Record<GateStatus, number> = { idle: 0, active: 1, passed: 2, pink: 3 };

// scene is a pure function of (p, decision, mode); cache the last result per frame
let cache: { p: number; d: string; m: string; s: SceneState } | null = null;
const glide = { p: -1 };
const now = () => (glide.p < 0 ? progress.boundary.current : glide.p);
function scene(): SceneState {
  const p = now();
  const { decision, mode } = useSite.getState();
  if (cache && cache.p === p && cache.d === decision && cache.m === mode) return cache.s;
  const s = sceneState(p, decision, mode);
  cache = { p, d: decision, m: mode, s };
  return s;
}

interface Anim {
  pane: number;
  shardT: number;
  shardOn: boolean;
}

/* ---------- textures ---------- */

function paintPacket(canvas: HTMLCanvasElement, kind: "question" | "sql" | "plsql") {
  const ctx = canvas.getContext("2d")!;
  const W = canvas.width;
  const H = canvas.height;
  ctx.fillStyle = "#080d16";
  ctx.fillRect(0, 0, W, H);
  const mono = '"JetBrains Mono", ui-monospace, monospace';
  ctx.textBaseline = "top";
  ctx.font = `500 26px ${mono}`;
  ctx.fillStyle = "#8195ae";
  ctx.fillText(kind === "question" ? "[QUESTION]" : kind === "sql" ? "[PROPOSED SQL · NOT RUN]" : "[PROPOSED PL/SQL · NOT RUN]", 40, 28);
  if (kind === "question") {
    ctx.font = `700 46px ${mono}`;
    ctx.fillStyle = "#f0f4fc";
    const words = scenarios[0].question.split(" ");
    let line = "";
    let y = 100;
    for (const w of words) {
      if ((line + " " + w).trim().length > 52) {
        ctx.fillText(line, 40, y);
        y += 64;
        line = w;
      } else line = (line + " " + w).trim();
    }
    ctx.fillText(line, 40, y);
    return;
  }
  const lines = kind === "sql" ? scenarios[0].sql : [...gated.sql];
  ctx.font = `500 27px ${mono}`;
  const colors = { kw: "#79c0ff", fn: "#f2c179", str: "#8fd1ae", num: "#f0f4fc", txt: "#a9b7cc" } as const;
  lines.slice(0, 7).forEach((raw, i) => {
    const l = raw.length > 100 ? raw.slice(0, 99) + "…" : raw;
    let x = 40;
    for (const t of tokenize(l)) {
      ctx.fillStyle = colors[t.k];
      ctx.fillText(t.v, x, 80 + i * 70);
      x += ctx.measureText(t.v).width;
    }
  });
}

function makeTex(kind: "question" | "sql" | "plsql") {
  const c = document.createElement("canvas");
  c.width = 1800;
  c.height = 620;
  paintPacket(c, kind);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 4;
  return { tex: t, canvas: c, kind };
}

function labelTex(text: string) {
  const c = document.createElement("canvas");
  c.width = 512;
  c.height = 96;
  const draw = () => {
    const ctx = c.getContext("2d")!;
    ctx.clearRect(0, 0, 512, 96);
    ctx.fillStyle = "#fff";
    ctx.font = '700 44px "JetBrains Mono", ui-monospace, monospace';
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(text.toUpperCase(), 256, 50);
  };
  draw();
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return { tex: t, redraw: () => { draw(); t.needsUpdate = true; } };
}

/* ---------- rails ---------- */

function Rails() {
  const geo = useMemo(() => {
    const pts: number[] = [];
    const y = -1.15;
    for (const x of [-1.7, 1.7]) pts.push(x, y, 8, x, y, -42);
    for (let z = 8; z >= -42; z -= 1) for (const x of [-1.7, 1.7]) pts.push(x, y, z, x + (x < 0 ? -0.14 : 0.14), y, z);
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
    return g;
  }, []);
  const mat = useMemo(() => new THREE.LineBasicMaterial({ color: "#25364c" }), []);
  useEffect(() => () => { geo.dispose(); mat.dispose(); }, [geo, mat]);
  return <lineSegments geometry={geo} material={mat} />;
}

/* ---------- gate ---------- */

const PANE_VERT = /* glsl */ `varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.0); }`;
const PANE_FRAG = /* glsl */ `
varying vec2 vUv;
uniform float uTime; uniform float uState; uniform float uProgress; uniform float uScan; uniform float uWave; uniform float uPulse;
void main(){
  if (abs(vUv.x - 0.5) * 2.0 < uProgress) discard;
  vec3 c = vec3(0.145, 0.212, 0.298);
  float fill = 0.012;
  if (uState > 0.5 && uState < 1.5) { c = vec3(0.475, 0.686, 1.0); fill = 0.035; }
  else if (uState > 1.5 && uState < 2.5) { c = vec3(0.23, 0.353, 0.549); fill = 0.02; }
  else if (uState > 2.5) { c = vec3(0.957, 0.651, 0.678); fill = 0.1; }
  float line = smoothstep(0.38, 0.5, abs(fract(vUv.y * 46.0 + uTime * 0.05) - 0.5));
  float a = fill + line * (uState > 0.5 ? 0.13 : 0.06);
  vec3 hi = vec3(0.78, 0.88, 1.0);
  if (uScan > 0.0 && uScan < 1.0) { float b = exp(-pow((vUv.y - (1.0 - uScan)) * 22.0, 2.0)); a += b * 0.55; c = mix(c, hi, b); }
  if (uWave > 0.0 && uWave < 1.0) { float r = exp(-pow((length((vUv - 0.5) * vec2(1.48, 1.0)) - uWave * 0.9) * 24.0, 2.0)) * (1.0 - uWave); a += r * 0.8; c = mix(c, hi, r); }
  a += uPulse * 0.14;
  gl_FragColor = vec4(c, a);
}`;

function Gate({ i, anim }: { i: number; anim: React.RefObject<Anim> }) {
  const z = gateZ(i);
  const bars = useMemo(() => new THREE.MeshBasicMaterial({ color: BAR_COLOR.idle }), []);
  const brackets = useMemo(() => new THREE.MeshBasicMaterial({ color: "#3a5a8c" }), []);
  const label = useRef<THREE.MeshBasicMaterial>(null);
  const status = useRef<GateStatus | "">("");
  const group = useRef<THREE.Group>(null);
  const lt = useMemo(() => labelTex(GATE_NAMES[i]), [i]);
  const paneMat = useMemo(
    () =>
      new THREE.ShaderMaterial({
        vertexShader: PANE_VERT,
        fragmentShader: PANE_FRAG,
        transparent: true,
        depthWrite: false,
        side: THREE.DoubleSide,
        uniforms: { uTime: { value: 0 }, uState: { value: 0 }, uProgress: { value: 0 }, uScan: { value: 0 }, uWave: { value: 0 }, uPulse: { value: 0 } },
      }),
    [],
  );
  const corner = useRef<(THREE.Group | null)[]>([]);
  const stamp = useRef<THREE.MeshBasicMaterial>(null);
  const verdicts = useMemo(() => [VERDICT[i], ...(PROGRAM[i] ?? [])].map(labelTex), [i]);
  const { invalidate } = useThree();
  useEffect(() => {
    document.fonts?.load('700 44px "JetBrains Mono"').then(() => {
      lt.redraw();
      verdicts.forEach((v) => v.redraw());
      invalidate();
    });
    return () => {
      lt.tex.dispose();
      verdicts.forEach((v) => v.tex.dispose());
      paneMat.dispose();
      bars.dispose();
      brackets.dispose();
    };
  }, [lt, verdicts, paneMat, bars, brackets, invalidate]);

  useFrame((state) => {
    // Gates the camera is passing would fill the screen; show all of them only from the side overview.
    const cam = state.camera.position;
    if (group.current) group.current.visible = cam.x > 6 || cam.z - z > 4.6;
    const s = scene().gates[i];
    if (status.current !== s) {
      status.current = s;
      bars.color.set(BAR_COLOR[s]);
      brackets.color.set(s === "idle" ? "#3a5a8c" : BAR_COLOR[s]);
      label.current?.color.set(LABEL_COLOR[s]);
      paneMat.uniforms.uState.value = STATE_NUM[s];
    }
    paneMat.uniforms.uTime.value = state.clock.elapsedTime;
    if (i === 3) paneMat.uniforms.uProgress.value = anim.current!.pane;

    // Everything below follows the packet's position, so it scrubs forwards and backwards.
    const sc = scene();
    const second = now() >= 0.55 && sc.packets[1].visible;
    const pk = sc.packets[second ? 1 : 0];
    const gap = pk.z - z;
    const near = pk.visible ? Math.max(0, 1 - Math.abs(gap) / 2.4) : 0;
    const u = paneMat.uniforms;
    u.uScan.value = pk.visible ? (1.2 - gap) / 2.4 : 0;
    u.uWave.value = pk.visible ? -gap / 2.4 : 0;
    const waiting = i === 3 && second && sc.halted && useSite.getState().decision === "none" && now() < 0.95;
    u.uPulse.value = waiting ? 0.5 + 0.5 * Math.sin(state.clock.elapsedTime * 3.2) : 0;
    if (waiting) invalidate();
    group.current?.scale.setScalar(1 + 0.035 * near);
    corner.current.forEach((c, k) => c?.position.set((corners[k][0] * W) / 2 * (1 - 0.07 * near), (corners[k][1] * H) / 2 * (1 - 0.09 * near), 0));

    const m = stamp.current;
    if (!m) return;
    const d = useSite.getState().decision;
    const v = !second ? 0 : i === 3 ? (d === "approved" ? 2 : d === "denied" ? 3 : 1) : 1;
    const reached = gap < 0.6 && (!second || i <= 3 || d === "approved") && (pk.visible || (second && d === "denied" && i <= 3));
    m.opacity = reached ? Math.min(1, (0.6 - gap) / 0.6) : 0;
    const map = verdicts[v]?.tex ?? verdicts[0].tex;
    if (m.map !== map) m.map = map;
    m.color.set(second && i >= 1 && i <= 3 && d !== "approved" ? (i === 3 ? "#f4a6ad" : "#f2c179") : "#8fd1ae");
  });

  const T = 0.028;
  const W = 3.4;
  const H = 2.3;
  const B = 0.22;
  const BT = 0.06;
  const corners: [number, number][] = [
    [-1, 1],
    [1, 1],
    [-1, -1],
    [1, -1],
  ];
  return (
    <group ref={group} position={[0, 0, z]}>
      <mesh position={[0, H / 2, 0]} material={bars}>
        <boxGeometry args={[W + T, T, T]} />
      </mesh>
      <mesh position={[0, -H / 2, 0]} material={bars}>
        <boxGeometry args={[W + T, T, T]} />
      </mesh>
      <mesh position={[-W / 2, 0, 0]} material={bars}>
        <boxGeometry args={[T, H, T]} />
      </mesh>
      <mesh position={[W / 2, 0, 0]} material={bars}>
        <boxGeometry args={[T, H, T]} />
      </mesh>
      {corners.map(([sx, sy], k) => (
        <group key={k} ref={(el) => void (corner.current[k] = el)} position={[(sx * W) / 2, (sy * H) / 2, 0]}>
          <mesh position={[(-sx * B) / 2, 0, 0]} material={brackets}>
            <boxGeometry args={[B, BT, BT]} />
          </mesh>
          <mesh position={[0, (-sy * B) / 2, 0]} material={brackets}>
            <boxGeometry args={[BT, B, BT]} />
          </mesh>
        </group>
      ))}
      <mesh position={[0, H / 2 - 0.24, 0.02]}>
        <planeGeometry args={[1.5, 0.28]} />
        <meshBasicMaterial ref={stamp} map={verdicts[0].tex} transparent opacity={0} depthWrite={false} />
      </mesh>
      <mesh material={paneMat}>
        <planeGeometry args={[W - 0.06, H - 0.06]} />
      </mesh>
      <mesh position={[0, H / 2 + 0.3, 0]}>
        <planeGeometry args={[1.5, 0.28]} />
        <meshBasicMaterial ref={label} map={lt.tex} transparent color={LABEL_COLOR.idle} depthWrite={false} />
      </mesh>
    </group>
  );
}

const VERDICT = ["PARSED", "READ ONLY", "ALLOWED", "NOT NEEDED", "RAN", "CHECKED", "LOGGED"];
const PROGRAM: Record<number, string[]> = { 1: ["WRITES ROWS"], 2: ["ASK FIRST"], 3: ["YOUR CALL", "APPROVED", "DENIED"] };

/** The floor lights up behind the statement: a record of how far it was allowed to get. */
function Trace() {
  const g = useRef<THREE.Group>(null);
  const glow = useRef<THREE.MeshBasicMaterial>(null);
  const core = useRef<THREE.MeshBasicMaterial>(null);
  useFrame(() => {
    const sc = scene();
    const pk = sc.packets[now() >= 0.55 && sc.packets[1].visible ? 1 : 0];
    const len = Math.max(0.001, 4 - pk.z);
    if (!g.current) return;
    g.current.visible = pk.visible;
    g.current.scale.z = len;
    g.current.position.z = 4 - len / 2;
    glow.current?.color.set(PACKET_COLOR[pk.color]);
    core.current?.color.set(PACKET_COLOR[pk.color]);
  });
  return (
    <group ref={g} position={[0, -1.14, 0]}>
      <mesh rotation={[-Math.PI / 2, 0, 0]}>
        <planeGeometry args={[0.9, 1]} />
        <meshBasicMaterial ref={glow} transparent opacity={0.13} depthWrite={false} />
      </mesh>
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.004, 0]}>
        <planeGeometry args={[0.05, 1]} />
        <meshBasicMaterial ref={core} />
      </mesh>
    </group>
  );
}

/* ---------- packet ---------- */

function Packet({ which, tex }: { which: 0 | 1; tex: { q: THREE.Texture; sql: THREE.Texture; plsql: THREE.Texture } }) {
  const g = useRef<THREE.Group>(null);
  const edge = useRef<THREE.LineBasicMaterial>(null);
  const edges = useMemo(() => new THREE.EdgesGeometry(new THREE.BoxGeometry(1.8, 0.62, 0.05)), []);
  useEffect(() => () => edges.dispose(), [edges]);
  useFrame(() => {
    const p = scene().packets[which];
    const grp = g.current;
    if (!grp) return;
    grp.visible = p.visible;
    grp.position.set(0, 0, p.z);
    grp.rotation.y = p.flip * Math.PI;
    edge.current?.color.set(PACKET_COLOR[p.color]);
  });
  return (
    <group ref={g}>
      <lineSegments geometry={edges}>
        <lineBasicMaterial ref={edge} color="#79afff" />
      </lineSegments>
      <mesh position={[0, 0, 0.0255]}>
        <planeGeometry args={[1.78, 0.6]} />
        <meshBasicMaterial map={which === 0 ? tex.q : tex.sql} toneMapped={false} />
      </mesh>
      <mesh position={[0, 0, -0.0255]} rotation={[0, Math.PI, 0]}>
        <planeGeometry args={[1.78, 0.6]} />
        <meshBasicMaterial map={which === 0 ? tex.sql : tex.plsql} toneMapped={false} />
      </mesh>
    </group>
  );
}

function Trail({ tier }: { tier: Tier }) {
  const mesh = useRef<THREE.InstancedMesh>(null);
  const geo = useMemo(() => new THREE.PlaneGeometry(1.7, 0.5), []);
  const mat = useMemo(() => new THREE.MeshBasicMaterial({ color: "#ffffff", side: THREE.DoubleSide, depthWrite: false }), []);
  const m4 = useMemo(() => new THREE.Matrix4(), []);
  const col = useMemo(() => new THREE.Color(), []);
  useEffect(() => () => { geo.dispose(); mat.dispose(); }, [geo, mat]);
  useFrame(() => {
    const im = mesh.current;
    if (!im) return;
    const p = now();
    const { decision, mode } = useSite.getState();
    const s = scene();
    const idx = s.packets[1].visible && p >= 0.58 ? 1 : p < 0.52 ? 0 : -1;
    if (idx < 0 || tier === "B") {
      im.visible = false;
      return;
    }
    const prev = sceneState(Math.max(0, p - 0.012), decision, mode).packets[idx as 0 | 1].z;
    const cur = s.packets[idx as 0 | 1];
    const run = prev - cur.z; // positive when moving to -z
    if (run < 0.08) {
      im.visible = false;
      return;
    }
    im.visible = true;
    const base = new THREE.Color(PACKET_COLOR[cur.color]);
    for (let i = 0; i < 14; i++) {
      const f = (i + 1) / 14;
      m4.makeTranslation(0, 0, cur.z + Math.min(run, 5) * f * 1.1);
      im.setMatrixAt(i, m4);
      col.copy(base).multiplyScalar(0.3 * Math.pow(1 - f, 2));
      im.setColorAt(i, col);
    }
    im.instanceMatrix.needsUpdate = true;
    if (im.instanceColor) im.instanceColor.needsUpdate = true;
  });
  return <instancedMesh ref={mesh} args={[geo, mat, 14]} frustumCulled={false} visible={false} />;
}

function Shards({ anim }: { anim: React.RefObject<Anim> }) {
  const mesh = useRef<THREE.InstancedMesh>(null);
  const COLS = 24;
  const ROWS = 8;
  const geo = useMemo(() => new THREE.BoxGeometry((1.8 / COLS) * 0.9, (0.62 / ROWS) * 0.9, 0.05), []);
  const mat = useMemo(() => new THREE.MeshBasicMaterial({ color: "#f2c179", transparent: true, depthWrite: false }), []);
  const seeds = useMemo(() => {
    const r = mulberry32(5);
    return Array.from({ length: COLS * ROWS }, (_, n) => ({
      x: ((n % COLS) + 0.5) / COLS * 1.8 - 0.9,
      y: (Math.floor(n / COLS) + 0.5) / ROWS * 0.62 - 0.31,
      vx: (r() * 2 - 1) * 0.5,
      vy: r() * 0.9,
      vz: (r() * 2 - 1) * 0.5,
      rx: (r() * 2 - 1) * 4,
      rz: (r() * 2 - 1) * 4,
    }));
  }, []);
  const m4 = useMemo(() => new THREE.Matrix4(), []);
  const e = useMemo(() => new THREE.Euler(), []);
  const qq = useMemo(() => new THREE.Quaternion(), []);
  const pos = useMemo(() => new THREE.Vector3(), []);
  const one = useMemo(() => new THREE.Vector3(1, 1, 1), []);
  const { invalidate } = useThree();
  useEffect(() => () => { geo.dispose(); mat.dispose(); }, [geo, mat]);
  useFrame((_, dt) => {
    const im = mesh.current;
    const a = anim.current!;
    if (!im) return;
    if (!a.shardOn) {
      im.visible = false;
      return;
    }
    a.shardT += Math.min(dt, 0.05);
    const t = a.shardT;
    im.visible = true;
    const z0 = scene().packets[1].z;
    seeds.forEach((s, n) => {
      pos.set(s.x + s.vx * t, s.y + s.vy * t - 4.2 * t * t * 0.5, z0 + s.vz * t);
      e.set(s.rx * t, 0, s.rz * t);
      qq.setFromEuler(e);
      m4.compose(pos, qq, one);
      im.setMatrixAt(n, m4);
    });
    im.instanceMatrix.needsUpdate = true;
    mat.opacity = 1 - clamp((t - 0.5) / 1.4);
    if (t < 2.1) invalidate();
    else im.visible = false;
  });
  return <instancedMesh ref={mesh} args={[geo, mat, COLS * ROWS]} frustumCulled={false} visible={false} />;
}

/* ---------- camera ---------- */

function CameraRig({ tier }: { tier: Tier }) {
  const { camera, invalidate } = useThree();
  const pos = useRef(new THREE.Vector3());
  const tgt = useRef(new THREE.Vector3());
  const init = useRef(false);
  const want = useMemo(() => new THREE.Vector3(), []);
  const wantT = useMemo(() => new THREE.Vector3(), []);
  useFrame((_, dt) => {
    const s = scene();
    const B = tier === "B";
    const zf = s.followZ;
    const k = s.overview;
    const fx = B ? 0.9 : 3.4;
    const fy = B ? 1.25 : 1.7;
    const fz = B ? 6.4 : 7.5;
    want.set(THREE.MathUtils.lerp(fx, B ? 3 : 18, k), THREE.MathUtils.lerp(fy, B ? 9 : 8, k), THREE.MathUtils.lerp(zf + fz, B ? 12 : -16, k));
    wantT.set(0, B ? 0 : -0.35 * (1 - k), THREE.MathUtils.lerp(zf - 3, -18, k));
    if (tier === "A") {
      want.x += pointer.x * 0.15;
      want.y += pointer.y * 0.15;
    }
    if (!init.current) {
      pos.current.copy(want);
      tgt.current.copy(wantT);
      init.current = true;
    }
    const d = Math.min(dt, 0.1);
    const L = 6;
    pos.current.set(
      THREE.MathUtils.damp(pos.current.x, want.x, L, d),
      THREE.MathUtils.damp(pos.current.y, want.y, L, d),
      THREE.MathUtils.damp(pos.current.z, want.z, L, d),
    );
    tgt.current.set(
      THREE.MathUtils.damp(tgt.current.x, wantT.x, L, d),
      THREE.MathUtils.damp(tgt.current.y, wantT.y, L, d),
      THREE.MathUtils.damp(tgt.current.z, wantT.z, L, d),
    );
    camera.position.copy(pos.current);
    camera.lookAt(tgt.current);
    if (pos.current.distanceTo(want) > 0.002 || tgt.current.distanceTo(wantT) > 0.002) invalidate();
  });
  return null;
}

/* ---------- scene ---------- */

export function BoundaryScene({ tier }: { tier: Tier }) {
  const anim = useRef<Anim>({ pane: 0, shardT: 0, shardOn: false });
  const { invalidate } = useThree();
  const tex = useMemo(() => ({ q: makeTex("question"), sql: makeTex("sql"), plsql: makeTex("plsql") }), []);

  useEffect(() => {
    document.fonts?.load('500 27px "JetBrains Mono"').then(() => {
      Object.values(tex).forEach((t) => {
        paintPacket(t.canvas, t.kind);
        t.tex.needsUpdate = true;
      });
      invalidate();
    });
    const unsub = useSite.subscribe((n, o) => {
      // a short buzz on phones when the visitor decides
      if (n.decision !== o.decision && n.decision !== "none") navigator.vibrate?.(n.decision === "denied" ? [30, 40, 60] : 25);
      invalidate();
    });
    frame.invalidate = invalidate;
    return () => {
      unsub();
      glide.p = -1;
      Object.values(tex).forEach((t) => t.tex.dispose());
    };
  }, [tex, invalidate]);

  // weight: the scene eases toward the scroll position instead of snapping to each wheel tick
  useFrame((_, dt) => {
    const t = progress.boundary.current;
    glide.p = glide.p < 0 ? t : THREE.MathUtils.damp(glide.p, t, 7, Math.min(dt, 0.1));
    if (Math.abs(glide.p - t) < 0.0004) glide.p = t;
    else invalidate();
  }, -2);

  // time-based parts: pane parting and shard fall. Both reset when the state does.
  useFrame((_, dt) => {
    const s = scene();
    const a = anim.current;
    const target = s.approvalParted ? 1 : 0;
    const before = a.pane;
    a.pane = THREE.MathUtils.damp(a.pane, target, 4, Math.min(dt, 0.1));
    if (Math.abs(a.pane - target) < 0.002) a.pane = target;
    if (a.pane !== before) invalidate();
    if (s.shardsActive !== a.shardOn) {
      a.shardOn = s.shardsActive;
      a.shardT = 0;
      invalidate();
    }
  }, -1);

  return (
    <>
      <Rails />
      <Trace />
      {Array.from({ length: GATE_COUNT }, (_, i) => (
        <Gate key={i} i={i} anim={anim} />
      ))}
      <Packet which={0} tex={{ q: tex.q.tex, sql: tex.sql.tex, plsql: tex.plsql.tex }} />
      <Packet which={1} tex={{ q: tex.q.tex, sql: tex.sql.tex, plsql: tex.plsql.tex }} />
      <Trail tier={tier} />
      <Shards anim={anim} />
      <CameraRig tier={tier} />
    </>
  );
}
