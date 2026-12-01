"use client";

import { CameraControls, Grid } from "@react-three/drei";
import { Canvas, useThree } from "@react-three/fiber";
import { type RefObject, useEffect, useMemo } from "react";

import { machineAnchors, PAD_DEPTH, zoneAnchors } from "@/components/twin/label-anchors";
import { LabelProjector } from "@/components/twin/label-projector";
import { TwinMachine } from "@/components/twin/twin-machine";
import type { AnomalyStatus, Limit, MachineSummary, RiskLevel } from "@/lib/api";
import { HOME_VIEW, homeView, layoutMachines, type ViewMode, ZONES } from "@/lib/twin";

const BACKGROUND = "#0b1222";
const FLOOR = "#1a2436";
const PAD = "#22304b";
const STEEL = "#2b364d";
const SAFETY_LINE = "#7c6a2e"; // muted amber floor marking, not a status colour

const FOCUS_OFFSET = [5.5, 4.5, 7] as const;

type Props = {
  machines: MachineSummary[];
  limits: Record<string, Partial<Record<string, Limit>>>;
  /** Predicted failure-risk level per machine id (absent without a prediction). */
  risks: Record<string, RiskLevel>;
  /** Anomaly status per machine id (milestone 5). */
  anomalies: Record<string, AnomalyStatus>;
  mode: ViewMode;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  controlsRef: RefObject<CameraControls | null>;
  /** DOM labels (rendered by TwinLabels) to position each frame, by anchor key. */
  labels: RefObject<Map<string, HTMLElement>>;
};

/** Zone pads; static, so drawn once. A pad fits two machines plus margins. */
function Zones() {
  return (
    <>
      {Object.values(ZONES)
        .filter((z) => z.id !== "unassigned")
        .map((z) => {
          const width = z.spacing + 4.2;
          return (
            <group key={z.id} position={[z.center[0], 0, z.center[1]]}>
              <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.005, 0]} receiveShadow>
                <planeGeometry args={[width, PAD_DEPTH]} />
                <meshStandardMaterial color={PAD} roughness={0.95} />
              </mesh>
              {/* Painted boundary, front and back */}
              {[PAD_DEPTH / 2, -PAD_DEPTH / 2].map((dz) => (
                <mesh key={dz} rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.01, dz]}>
                  <planeGeometry args={[width, 0.08]} />
                  <meshBasicMaterial color={SAFETY_LINE} />
                </mesh>
              ))}
            </group>
          );
        })}
    </>
  );
}

/** Building shell and utilities (walls, columns, pipe rack, cable tray). Static. */
function Building() {
  const columns = useMemo(() => [-18, -9, 0, 9, 18], []);
  return (
    <group>
      {/* Back and left walls */}
      <mesh position={[0, 2.5, -10.5]} receiveShadow>
        <boxGeometry args={[40, 5, 0.3]} />
        <meshStandardMaterial color="#121a29" roughness={0.9} />
      </mesh>
      <mesh position={[-20, 2.5, 0]} receiveShadow>
        <boxGeometry args={[0.3, 5, 21]} />
        <meshStandardMaterial color="#121a29" roughness={0.9} />
      </mesh>
      {columns.map((x) => (
        <mesh key={x} position={[x, 2.5, -10.1]} castShadow>
          <boxGeometry args={[0.45, 5, 0.45]} />
          <meshStandardMaterial color={STEEL} metalness={0.4} roughness={0.6} />
        </mesh>
      ))}
      {/* Pipe rack along the back wall, feeding the pumping station and compressor house */}
      {[3.2, 3.6].map((y, i) => (
        <mesh key={y} position={[-2, y, -9.2]} rotation={[0, 0, Math.PI / 2]} castShadow>
          <cylinderGeometry args={[0.12 + i * 0.04, 0.12 + i * 0.04, 30, 16]} />
          <meshStandardMaterial color="#3d4a63" metalness={0.6} roughness={0.4} />
        </mesh>
      ))}
      {[-15, -9, -3, 3, 9].map((x) => (
        <mesh key={x} position={[x, 1.8, -9.2]} castShadow>
          <boxGeometry args={[0.15, 3.6, 0.15]} />
          <meshStandardMaterial color={STEEL} metalness={0.4} roughness={0.6} />
        </mesh>
      ))}
      {/* Overhead cable tray above the drive hall */}
      <mesh position={[1, 4.2, 5]} castShadow>
        <boxGeometry args={[20, 0.08, 0.6]} />
        <meshStandardMaterial color={STEEL} metalness={0.5} roughness={0.5} />
      </mesh>
      {/* Central walkway markings */}
      {[-0.6, 0.6].map((z) => (
        <mesh key={z} rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.006, z]}>
          <planeGeometry args={[34, 0.08]} />
          <meshBasicMaterial color={SAFETY_LINE} />
        </mesh>
      ))}
    </group>
  );
}

/** Fits the home view to the canvas shape on load and when the canvas is resized. */
function FitHomeView({ controlsRef, active }: { controlsRef: RefObject<CameraControls | null>; active: boolean }) {
  const aspect = useThree((s) => s.size.width / Math.max(1, s.size.height));
  useEffect(() => {
    const c = controlsRef.current;
    if (!c || !active) return;
    const { position: p, target: t } = homeView(aspect);
    void c.setLookAt(p[0], p[1], p[2], t[0], t[1], t[2], false);
  }, [controlsRef, aspect, active]);
  return null;
}

/** Moves the camera to the selected machine (smoothly) when the selection changes. */
function FocusOnSelection({
  controlsRef,
  target,
}: {
  controlsRef: RefObject<CameraControls | null>;
  target: [number, number, number] | null;
}) {
  useEffect(() => {
    const c = controlsRef.current;
    if (!c || !target) return;
    const [x, , z] = target;
    void c.setLookAt(x + FOCUS_OFFSET[0], FOCUS_OFFSET[1], z + FOCUS_OFFSET[2], x, 0.8, z, true);
  }, [controlsRef, target]);
  return null;
}

export default function FactoryScene({
  machines,
  limits,
  risks,
  anomalies,
  mode,
  selectedId,
  onSelect,
  controlsRef,
  labels,
}: Props) {
  // Layout depends only on ids and types, so live readings never move machines.
  const layoutKey = machines.map((m) => `${m.id}:${m.machine_type}`).join("|");
  const layout = useMemo(
    () => layoutMachines(machines),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed on identity, not readings
    [layoutKey],
  );
  const anchors = useMemo(
    () => [...zoneAnchors(), ...machineAnchors(machines, layout)],
    // eslint-disable-next-line react-hooks/exhaustive-deps -- anchors follow the layout only
    [layout],
  );
  const selectedPosition = selectedId ? (layout.get(selectedId)?.position ?? null) : null;

  return (
    <Canvas
      shadows
      dpr={[1, 1.75]}
      camera={{ position: [...HOME_VIEW.position], fov: 40, near: 0.5, far: 200 }}
      gl={{ antialias: true }}
      onPointerMissed={() => onSelect(null)}
      aria-label="3D factory floor with live machine states"
    >
      <color attach="background" args={[BACKGROUND]} />
      <fog attach="fog" args={[BACKGROUND, 38, 80]} />
      <ambientLight intensity={0.6} />
      <hemisphereLight args={["#b5d4ff", "#0b1222", 1.0]} />
      <directionalLight
        position={[12, 22, 14]}
        intensity={2.4}
        castShadow
        shadow-mapSize={[2048, 2048]}
        shadow-camera-left={-24}
        shadow-camera-right={24}
        shadow-camera-top={20}
        shadow-camera-bottom={-20}
        shadow-bias={-0.0005}
      />

      <mesh rotation={[-Math.PI / 2, 0, 0]} receiveShadow>
        <planeGeometry args={[44, 26]} />
        <meshStandardMaterial color={FLOOR} roughness={0.95} />
      </mesh>
      <Grid
        position={[0, 0.002, 0]}
        args={[44, 26]}
        cellSize={1}
        cellColor="#1b2740"
        sectionSize={5}
        sectionColor="#24365a"
        fadeDistance={60}
      />
      <Building />
      <Zones />

      {machines.map((m) => {
        const placement = layout.get(m.id);
        if (!placement) return null;
        return (
          <TwinMachine
            key={m.id}
            machine={m}
            limits={limits[m.id]}
            risk={risks[m.id]}
            anomaly={anomalies[m.id]}
            placement={placement}
            mode={mode}
            selected={m.id === selectedId}
            onSelect={onSelect}
          />
        );
      })}

      <CameraControls
        ref={controlsRef}
        makeDefault
        minDistance={5}
        maxDistance={48}
        maxPolarAngle={Math.PI * 0.46}
        smoothTime={0.35}
      />
      <FitHomeView controlsRef={controlsRef} active={selectedId === null} />
      <FocusOnSelection controlsRef={controlsRef} target={selectedPosition} />
      <LabelProjector anchors={anchors} labels={labels} />
    </Canvas>
  );
}
