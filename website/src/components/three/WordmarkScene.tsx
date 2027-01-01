import { useTheme } from "@/lib/theme";
import { useFrame, useThree } from "@react-three/fiber";
import { useEffect, useLayoutEffect, useMemo, useRef } from "react";
import * as THREE from "three";
import { clamp, mulberry32 } from "@/lib/motion";
import { WORDMARK_COLS, WORDMARK_ROWS, wordmarkCells } from "@/lib/wordmark";
import { frame, pointer } from "./CanvasHost";

const VERT = /* glsl */ `
varying vec3 vN;
void main() {
  vN = normal;
  gl_Position = projectionMatrix * modelViewMatrix * instanceMatrix * vec4(position, 1.0);
}`;
// front face #79afff, sides 45%, top 70%, chosen by normal; no lights
const FRAG = /* glsl */ `
varying vec3 vN;
uniform vec3 uColor;
void main() {
  float k = vN.z > 0.5 ? 1.0 : (vN.y > 0.5 ? 0.7 : 0.45);
  gl_FragColor = vec4(uColor * k, 1.0);
}`;

const ease = (t: number) => 1 - Math.pow(1 - t, 3);
const ENTRY = 1.1;

export function WordmarkScene({ onShown }: { onShown?: () => void }) {
  const mesh = useRef<THREE.InstancedMesh>(null);
  const group = useRef<THREE.Group>(null);
  const { camera, size, invalidate } = useThree();
  const t0 = useRef(performance.now());
  const last = useRef(performance.now());
  const ripples = useRef<{ x: number; y: number; t: number }[]>([]);
  const tilt = useRef({ x: 0, y: 0 });
  const lastScroll = useRef(-1);
  const shown = useRef(false);

  const cells = useMemo(() => wordmarkCells(), []);
  const data = useMemo(() => {
    const r = mulberry32(11);
    return cells.map((c) => ({
      hx: c.x - WORDMARK_COLS / 2 + 0.5,
      hy: -(c.y - WORDMARK_ROWS / 2 + 0.5),
      ox: (r() * 2 - 1) * 6,
      oy: (r() * 2 - 1) * 6,
      oz: -10 + r() * 14,
      delay: c.x * 0.03,
      z: 0,
      col: c.x,
    }));
  }, [cells]);

  const geo = useMemo(() => new THREE.BoxGeometry(1, 1, 1), []);
  const mat = useMemo(
    () =>
      new THREE.ShaderMaterial({
        vertexShader: VERT,
        fragmentShader: FRAG,
        uniforms: { uColor: { value: new THREE.Vector3(0.4745, 0.6863, 1.0) } },
      }),
    [],
  );
  useEffect(
    () => () => {
      geo.dispose();
      mat.dispose();
    },
    [geo, mat],
  );

  const theme = useTheme();
  useEffect(() => {
    const v = (mat.uniforms.uColor.value as THREE.Vector3);
    if (theme === "light") v.set(0.1137, 0.3333, 0.7529);
    else v.set(0.4745, 0.6863, 1.0);
    window.dispatchEvent(new Event("resize"));
  }, [theme, mat]);

  // Frame the mark's bounding box.
  useLayoutEffect(() => {
    const cam = camera as THREE.PerspectiveCamera;
    cam.fov = 20;
    const aspect = size.width / Math.max(1, size.height);
    const tan = Math.tan(THREE.MathUtils.degToRad(cam.fov / 2));
    const halfW = WORDMARK_COLS / 2 + 0.8;
    const halfH = WORDMARK_ROWS / 2 + 0.6;
    const dist = Math.max(halfH / tan, halfW / (tan * aspect));
    cam.position.set(0, 0, dist);
    cam.lookAt(0, 0, 0);
    cam.updateProjectionMatrix();
    invalidate();
  }, [camera, size, invalidate]);

  useEffect(() => {
    const onScroll = () => invalidate();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, [invalidate]);

  const m4 = useMemo(() => new THREE.Matrix4(), []);
  const q = useMemo(() => new THREE.Quaternion(), []);
  const v3 = useMemo(() => new THREE.Vector3(), []);
  const s3 = useMemo(() => new THREE.Vector3(0.94, 0.94, 0.94), []);

  useFrame(() => {
    const im = mesh.current;
    if (!im) return;
    const now = performance.now();
    const dt = Math.min(0.05, (now - last.current) / 1000);
    last.current = now;
    const t = (now - t0.current) / 1000;
    const cam = camera as THREE.PerspectiveCamera;
    const aspect = size.width / Math.max(1, size.height);
    const th = Math.tan(THREE.MathUtils.degToRad(cam.fov / 2));
    const dist = cam.position.z;
    const px = pointer.x * th * aspect * dist;
    const py = pointer.y * th * dist;
    const active = pointer.inside;

    if (pointer.down) {
      ripples.current.push({ x: pointer.down.x * th * aspect * dist, y: pointer.down.y * th * dist, t });
      pointer.down = null;
    }
    ripples.current = ripples.current.filter((r) => t - r.t < 1.6);

    const sp = clamp(window.scrollY / (window.innerHeight * 0.9));
    let moving = t < ENTRY + 0.03 * WORDMARK_COLS + 0.1 || ripples.current.length > 0 || sp !== lastScroll.current;
    lastScroll.current = sp;

    for (let i = 0; i < data.length; i++) {
      const d = data[i];
      const e = ease(clamp((t - d.delay) / ENTRY));
      const dx = d.hx - px;
      const dy = d.hy - py;
      const dist2 = Math.sqrt(dx * dx + dy * dy);
      let target = active ? 0.8 * Math.pow(clamp(1 - dist2 / 2.5), 2) * (3 - 2 * clamp(1 - dist2 / 2.5)) : 0;
      for (const r of ripples.current) {
        const age = t - r.t;
        const rr = age * 9;
        const dd = Math.hypot(d.hx - r.x, d.hy - r.y);
        target += 0.9 * Math.exp(-Math.pow(dd - rr, 2) / 1.5) * Math.exp(-age * 1.6);
      }
      const before = d.z;
      d.z += (target - d.z) * (1 - Math.exp(-dt * 12));
      if (Math.abs(target - d.z) > 0.002 || Math.abs(before - d.z) > 0.0005) moving = true;
      const sep = -sp * d.col * 0.7;
      v3.set(d.hx + (1 - e) * d.ox, d.hy + (1 - e) * d.oy, d.z + sep + (1 - e) * d.oz);
      m4.compose(v3, q, s3);
      im.setMatrixAt(i, m4);
    }
    im.instanceMatrix.needsUpdate = true;

    const g = group.current;
    if (g) {
      const tx = active ? pointer.y * 0.0873 : 0; // 5 degrees
      const ty = active ? pointer.x * 0.0873 : 0;
      tilt.current.x += (tx - tilt.current.x) * (1 - Math.exp(-dt * 6));
      tilt.current.y += (ty - tilt.current.y) * (1 - Math.exp(-dt * 6));
      if (Math.abs(tx - tilt.current.x) > 0.0005 || Math.abs(ty - tilt.current.y) > 0.0005) moving = true;
      g.rotation.set(-tilt.current.x, tilt.current.y, 0);
    }
    if (!shown.current) {
      shown.current = true;
      onShown?.();
    }
    if (moving) invalidate();
  });

  useEffect(() => {
    frame.invalidate();
  }, []);

  return (
    <group ref={group}>
      <instancedMesh ref={mesh} args={[geo, mat, data.length]} frustumCulled={false} />
    </group>
  );
}
