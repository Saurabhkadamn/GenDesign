'use client';
import { Suspense, useEffect, useMemo, useRef, useState } from 'react';
import { Canvas, useThree, type ThreeEvent } from '@react-three/fiber';
import { Bounds, GizmoHelper, GizmoViewport, Grid, OrbitControls, useBounds, useGLTF } from '@react-three/drei';
import * as THREE from 'three';
import { useDark } from '@/lib/theme';
import { VIEWS, type ViewName } from './views';
import { round, type Pick, type Topology } from './types';

type Part = { id: string; body: string; geometry: THREE.BufferGeometry; position: THREE.Vector3; turn: THREE.Quaternion; color: THREE.Color };
export type StudyView = {
  title: string; unit: Record<string, string>;
  parts: { positions: string; indices: string; fields: Record<string, string>; moves: string[] }[];
};

const STOPS = ['#440154', '#3b528b', '#21918c', '#5ec962', '#fde725'].map((c) => new THREE.Color(c));
function colorAt(t: number, target: THREE.Color) {
  const at = Math.min(0.9999, Math.max(0, t)) * (STOPS.length - 1);
  return target.copy(STOPS[Math.floor(at)]).lerp(STOPS[Math.floor(at) + 1], at % 1);
}
function decode(text: string) {
  const bytes = Uint8Array.from(atob(text), (c) => c.charCodeAt(0));
  return bytes.buffer;
}

type Look = { name: ViewName; turn: number };
function Fit({ version, look }: { version: string; look?: Look }) {
  const bounds = useBounds(), camera = useThree((s) => s.camera), turned = useRef(0);
  useEffect(() => {
    if (!look || look.turn === turned.current) return;
    turned.current = look.turn;
    const { center, distance } = bounds.refresh().clip().getSize(), { from } = VIEWS[look.name];
    const way = from ? new THREE.Vector3(...from) : camera.position.clone().sub(center);
    bounds.moveTo(center.clone().addScaledVector(way.normalize(), distance)).lookAt({ target: center, up: [0, 0, 1] });
  }, [bounds, camera, look]);
  useEffect(() => {
    bounds.refresh().clip().fit();
  }, [bounds, version]);
  return null;
}

/** Triangles of one face, drawn slightly in front of the part. */
function FaceMark({ part, start, count, color }: { part: Part; start: number; count: number; color: string }) {
  const geometry = useMemo(() => {
    const source = part.geometry.index!.array.slice(start * 3, (start + count) * 3);
    const made = new THREE.BufferGeometry();
    made.setAttribute('position', part.geometry.getAttribute('position'));
    made.setAttribute('normal', part.geometry.getAttribute('normal'));
    made.setIndex(new THREE.BufferAttribute(new Uint32Array(source), 1));
    return made;
  }, [part, start, count]);
  return (
    <mesh geometry={geometry} raycast={() => null}>
      <meshStandardMaterial color={color} polygonOffset polygonOffsetFactor={-2} polygonOffsetUnits={-2} roughness={0.6} side={THREE.DoubleSide} />
    </mesh>
  );
}

function Edges({ part, topology, selected, onPick }: { part: Part; topology: Topology; selected: number[]; onPick: (index: number, event: ThreeEvent<MouseEvent>) => void }) {
  const edges = topology.bodies[part.body].edges, dark = useDark();
  const { geometry, owner } = useMemo(() => {
    const points: number[] = [], owner: number[] = [];
    edges.forEach((edge, index) => {
      for (let i = 1; i < edge.points.length; i += 1) {
        points.push(...edge.points[i - 1], ...edge.points[i]);
        owner.push(index);
      }
    });
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.Float32BufferAttribute(points, 3));
    return { geometry, owner };
  }, [edges]);
  const chosen = useMemo(() => {
    const points = selected.flatMap((i) => (edges[i]?.points ?? []).flatMap((p, n, all) => (n ? [...all[n - 1], ...p] : [])));
    const made = new THREE.BufferGeometry();
    made.setAttribute('position', new THREE.Float32BufferAttribute(points, 3));
    return made;
  }, [edges, selected]);
  return (
    <>
      <lineSegments geometry={geometry} onClick={(event) => event.index !== undefined && onPick(owner[Math.floor(event.index / 2)], event)}>
        <lineBasicMaterial color={dark ? '#0b0d10' : '#2a323c'} />
      </lineSegments>
      {selected.length > 0 && (
        <lineSegments geometry={chosen} raycast={() => null} renderOrder={3}>
          <lineBasicMaterial color="#d2601a" depthTest={false} />
        </lineSegments>
      )}
    </>
  );
}

function PartMesh({ part, topology, picks, glow, mode, onPick }: {
  part: Part; topology: Topology; picks: Pick[]; glow: string | null; mode: 'face' | 'edge'; onPick: (pick: Pick, add: boolean) => void;
}) {
  const body = topology.bodies[part.body];
  const mine = picks.filter((p) => p.instance === part.id);
  const add = (event: ThreeEvent<MouseEvent>) => event.nativeEvent.shiftKey || event.nativeEvent.ctrlKey || event.nativeEvent.metaKey;
  function face(event: ThreeEvent<MouseEvent>) {
    if (event.delta > 4 || event.faceIndex == null || mode !== 'face') return;
    event.stopPropagation();
    const index = body.faces.findIndex((f) => event.faceIndex! >= f.start && event.faceIndex! < f.start + f.count);
    const item = body.faces[index];
    if (!item) return;
    onPick({ instance: part.id, body: part.body, target: 'face', index, feature: item.feature, ref: item.ref,
      label: `${item.hole ? 'hole wall' : item.kind === 'plane' ? 'flat face' : `${item.kind} face`}${item.radius ? ` Ø${round(item.radius * 2)}` : ''}` }, add(event));
  }
  function edge(index: number, event: ThreeEvent<MouseEvent>) {
    if (event.delta > 4 || mode !== 'edge') return;
    event.stopPropagation();
    const item = body.edges[index];
    onPick({ instance: part.id, body: part.body, target: 'edge', index, feature: item.features[0], ref: item.ref,
      label: `${item.kind} edge, ${round(item.length)} mm${item.radius ? `, R${round(item.radius)}` : ''}` }, add(event));
  }
  return (
    <group position={part.position} quaternion={part.turn}>
      <mesh geometry={part.geometry} onClick={face}>
        <meshStandardMaterial color={part.color} metalness={0.1} roughness={0.7} side={THREE.DoubleSide} />
      </mesh>
      {glow && body.faces.filter((f) => f.feature === glow).map((f) => <FaceMark key={`g${f.start}`} part={part} start={f.start} count={f.count} color="#e3b96a" />)}
      {mine.filter((p) => p.target === 'face' && body.faces[p.index]).map((p) => (
        <FaceMark key={p.index} part={part} start={body.faces[p.index].start} count={body.faces[p.index].count} color="#e2762f" />
      ))}
      <Edges part={part} topology={topology} selected={mine.filter((p) => p.target === 'edge').map((p) => p.index)} onPick={edge} />
    </group>
  );
}

function Parts({ url, topology, hidden, ...rest }: {
  url: string; topology: Topology; hidden: string[]; picks: Pick[]; glow: string | null; mode: 'face' | 'edge'; onPick: (pick: Pick, add: boolean) => void;
}) {
  const { scene } = useGLTF(url);
  const parts = useMemo(() => {
    const found: Part[] = [];
    scene.traverse((node) => {
      if (!(node instanceof THREE.Mesh)) return;
      const id = String(node.userData.name ?? node.parent?.userData.name ?? node.name);
      const place = topology.instances[id];
      if (!place) return;
      const position = new THREE.Vector3(), turn = new THREE.Quaternion();
      new THREE.Matrix4().fromArray(place.matrix).decompose(position, turn, new THREE.Vector3());
      found.push({ id, body: place.body, geometry: node.geometry, position, turn,
        color: (node.material as THREE.MeshStandardMaterial).color });
    });
    return found;
  }, [scene, topology]);
  return parts.filter((p) => !hidden.includes(p.id)).map((part) => <PartMesh key={part.id} part={part} topology={topology} {...rest} />);
}

function StudyMesh({ view, field, scale }: { view: StudyView; field: string; scale: number }) {
  const shown = Object.keys(view.parts[0].fields).indexOf(field);
  const geometries = useMemo(() => {
    const fields = view.parts.map((p) => new Float32Array(decode(p.fields[field])));
    const { low, high } = range(fields);
    const color = new THREE.Color();
    return view.parts.map((part, number) => {
      const positions = new Float32Array(decode(part.positions));
      const moveText = part.moves[part.moves.length > 1 ? shown : 0];
      const moves = moveText ? new Float32Array(decode(moveText)) : null;
      if (moves) for (let i = 0; i < positions.length; i += 1) positions[i] += moves[i] * scale;
      const colors = new Float32Array(positions.length);
      fields[number].forEach((value, i) => colorAt((value - low) / (high - low || 1), color).toArray(colors, i * 3));
      const made = new THREE.BufferGeometry();
      made.setAttribute('position', new THREE.BufferAttribute(positions, 3));
      made.setAttribute('color', new THREE.BufferAttribute(colors, 3));
      made.setIndex(new THREE.BufferAttribute(new Uint32Array(decode(part.indices)), 1));
      made.computeVertexNormals();
      return made;
    });
  }, [view, field, scale, shown]);
  return geometries.map((geometry, i) => (
    <mesh key={i} geometry={geometry}><meshStandardMaterial vertexColors roughness={0.9} side={THREE.DoubleSide} /></mesh>
  ));
}
function range(fields: Float32Array[]) {
  let low = Infinity, high = -Infinity;
  for (const values of fields) for (const value of values) {
    low = Math.min(low, value);
    high = Math.max(high, value);
  }
  return { low, high };
}

/** Largest movement is drawn as about 6% of the part's size, so it can be seen. */
function goodScale(view: StudyView) {
  let size = 0, move = 0;
  for (const part of view.parts) {
    const p = new Float32Array(decode(part.positions));
    const { low, high } = range([p]);
    size = Math.max(size, high - low);
    if (part.moves[0]) for (const v of new Float32Array(decode(part.moves[0]))) move = Math.max(move, Math.abs(v));
  }
  return move ? (0.06 * size) / move : 0;
}

function useJson<T>(url?: string) {
  const [loaded, setLoaded] = useState<{ url: string; value?: T; failed?: boolean }>();
  useEffect(() => {
    if (!url) return;
    let active = true;
    fetch(url)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error('missing'))))
      .then((value: T) => active && setLoaded({ url, value }))
      .catch(() => active && setLoaded({ url, failed: true }));
    return () => {
      active = false;
    };
  }, [url]);
  return loaded?.url === url ? loaded : undefined;
}

export function StudioViewer({ view, study, onCloseStudy, version, hidden, picks, glow, mode, look, onPick, onClear }: {
  view: Record<string, string>; study?: string; onCloseStudy: () => void; version: string; hidden: string[]; picks: Pick[]; glow: string | null;
  mode: 'face' | 'edge'; look: Look; onPick: (pick: Pick, add: boolean) => void; onClear: () => void;
}) {
  const topology = useJson<Topology>(view['topology.json']);
  const result = useJson<StudyView>(study);
  if (!view['preview.glb'] && !study) return null;
  const shown = study ? result?.value : topology?.value;
  if (topology?.failed || result?.failed) return <div className="viewer-error" role="alert">The 3D view could not be loaded. Reload the page to try again.</div>;
  if (!shown) return <div className="viewer-loading">Loading geometry…</div>;
  return study && result?.value
    ? <StudyScene key={study} view={result.value} look={look} onClose={onCloseStudy} />
    : (
      <Scene version={version} look={look} onClear={onClear}>
        <Parts url={view['preview.glb']} topology={topology!.value!} hidden={hidden} picks={picks} glow={glow} mode={mode} onPick={onPick} />
      </Scene>
    );
}

function StudyScene({ view, look, onClose }: { view: StudyView; look: Look; onClose: () => void }) {
  const names = Object.keys(view.parts[0].fields);
  const [field, setField] = useState(names[0]);
  const natural = useMemo(() => goodScale(view), [view]);
  const [factor, setFactor] = useState(1);
  const limits = useMemo(() => range(view.parts.map((p) => new Float32Array(decode(p.fields[field])))), [view, field]);
  return (
    <>
      <Scene version={view.title} look={look} onClear={() => {}}><StudyMesh view={view} field={field} scale={natural * factor} /></Scene>
      <div className="st-legend">
        <div className="st-row">
          <label>Show <select value={field} onChange={(e) => setField(e.target.value)}>{names.map((n) => <option key={n}>{n}</option>)}</select></label>
          <button className="subtle-btn" onClick={onClose}>Back to the design</button>
        </div>
        <div className="st-scale" aria-hidden />
        <div className="st-row"><span>{round(limits.low)}</span><span>{view.unit[field]}</span><span>{round(limits.high)}</span></div>
        {natural > 0 && (
          <label>Movement shown ×{round(natural * factor, 3)}
            <input type="range" min={0} max={3} step={0.1} value={factor} onChange={(e) => setFactor(Number(e.target.value))} />
          </label>
        )}
      </div>
    </>
  );
}

function Scene({ children, version, look, onClear }: { children: React.ReactNode; version: string; look: Look; onClear: () => void }) {
  const dark = useDark();
  return (
    <Canvas camera={{ position: [160, -220, 170], up: [0, 0, 1], fov: 38 }} dpr={[1, 2]} onPointerMissed={onClear} raycaster={{ params: { Line: { threshold: 1 } } as THREE.RaycasterParameters }}>
      <ambientLight intensity={1.4} />
      <directionalLight position={[200, -200, 300]} intensity={2.4} />
      <directionalLight position={[-100, 150, 80]} intensity={1} />
      <Suspense fallback={null}>
        <Bounds margin={1.3}>{children}<Fit version={version} look={look} /></Bounds>
      </Suspense>
      <Grid infiniteGrid rotation={[Math.PI / 2, 0, 0]} sectionSize={50} cellSize={10} cellThickness={0.4} sectionThickness={0.7} cellColor={dark ? '#2b323b' : '#d3dae3'} sectionColor={dark ? '#3a434f' : '#b9c4d1'} fadeDistance={1500} />
      <OrbitControls makeDefault enableDamping dampingFactor={0.12} />
      <GizmoHelper alignment="bottom-right" margin={[60, 60]}><GizmoViewport axisColors={['#d0453b', '#3d9a50', '#2f6fdb']} labelColor="#ffffff" /></GizmoHelper>
    </Canvas>
  );
}
