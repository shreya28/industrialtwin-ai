"use client";

import { Canvas, useFrame } from "@react-three/fiber";
import { Grid, OrbitControls } from "@react-three/drei";
import { useRef } from "react";
import type { Group } from "three";

const STEEL = "#5b6f94";
const STEEL_DARK = "#34425f";
const ACCENT = "#38d3f5";

/**
 * Procedural geometry for a motor-driven centrifugal pump skid.
 * Geometry only — it is not bound to telemetry yet (see docs/ARCHITECTURE.md).
 */
function PumpAssembly() {
  const shaft = useRef<Group>(null);

  useFrame((_, delta) => {
    if (shaft.current) shaft.current.rotation.x += delta * 4;
  });

  return (
    <group position={[0, 0.35, 0]}>
      {/* Base skid */}
      <mesh position={[0, -0.3, 0]} receiveShadow>
        <boxGeometry args={[3.6, 0.12, 1.3]} />
        <meshStandardMaterial color={STEEL_DARK} metalness={0.3} roughness={0.5} />
      </mesh>

      {/* Motor body */}
      <mesh position={[-0.95, 0.25, 0]} rotation={[0, 0, Math.PI / 2]} castShadow>
        <cylinderGeometry args={[0.45, 0.45, 1.4, 48]} />
        <meshStandardMaterial color={STEEL} metalness={0.35} roughness={0.35} />
      </mesh>
      {/* Motor cooling fins */}
      {Array.from({ length: 9 }, (_, i) => (
        <mesh key={i} position={[-1.5 + i * 0.13, 0.25, 0]} rotation={[0, 0, Math.PI / 2]}>
          <torusGeometry args={[0.47, 0.018, 8, 48]} />
          <meshStandardMaterial color={STEEL_DARK} metalness={0.45} roughness={0.3} />
        </mesh>
      ))}

      {/* Coupling + rotating shaft */}
      <group ref={shaft} position={[0.05, 0.25, 0]}>
        <mesh rotation={[0, 0, Math.PI / 2]}>
          <cylinderGeometry args={[0.08, 0.08, 0.6, 24]} />
          <meshStandardMaterial color="#9fb3d1" metalness={0.9} roughness={0.2} />
        </mesh>
        <mesh rotation={[0, 0, Math.PI / 2]}>
          <cylinderGeometry args={[0.16, 0.16, 0.14, 6]} />
          <meshStandardMaterial color={ACCENT} emissive={ACCENT} emissiveIntensity={0.35} />
        </mesh>
      </group>

      {/* Pump volute */}
      <mesh position={[0.85, 0.25, 0]} rotation={[Math.PI / 2, 0, 0]} castShadow>
        <cylinderGeometry args={[0.55, 0.55, 0.5, 48]} />
        <meshStandardMaterial color={STEEL} metalness={0.35} roughness={0.35} />
      </mesh>
      {/* Discharge pipe */}
      <mesh position={[0.85, 0.95, 0]}>
        <cylinderGeometry args={[0.14, 0.14, 0.9, 24]} />
        <meshStandardMaterial color={STEEL_DARK} metalness={0.35} roughness={0.4} />
      </mesh>
      {/* Suction pipe */}
      <mesh position={[1.55, 0.25, 0]} rotation={[0, 0, Math.PI / 2]}>
        <cylinderGeometry args={[0.16, 0.16, 0.9, 24]} />
        <meshStandardMaterial color={STEEL_DARK} metalness={0.35} roughness={0.4} />
      </mesh>

      {/* Sensor mount points (where vibration/temperature sensors will attach) */}
      {[
        [-0.95, 0.72, 0],
        [0.85, 0.82, 0.2],
        [0.05, 0.45, 0.2],
      ].map((p, i) => (
        <mesh key={i} position={p as [number, number, number]}>
          <sphereGeometry args={[0.05, 16, 16]} />
          <meshStandardMaterial color={ACCENT} emissive={ACCENT} emissiveIntensity={1.2} />
        </mesh>
      ))}
    </group>
  );
}

export default function TwinScene() {
  return (
    <Canvas
      shadows="percentage"
      dpr={[1, 2]}
      camera={{ position: [4.6, 2.8, 4.8], fov: 38 }}
      gl={{ antialias: true }}
      aria-label="3D preview of a pump assembly"
    >
      <color attach="background" args={["#0b1222"]} />
      <fog attach="fog" args={["#0b1222", 7, 14]} />
      <ambientLight intensity={0.6} />
      <hemisphereLight args={["#9cc9ff", "#0b1222", 0.8]} />
      <directionalLight position={[4, 6, 3]} intensity={1.4} castShadow />
      <pointLight position={[-3, 2, -2]} intensity={8} color="#3b82f6" />
      <PumpAssembly />
      <Grid
        position={[0, 0, 0]}
        args={[20, 20]}
        cellSize={0.25}
        cellColor="#1d2a44"
        sectionSize={1}
        sectionColor="#24507a"
        fadeDistance={12}
        infiniteGrid
      />
      <OrbitControls enablePan={false} minDistance={3.5} maxDistance={9} autoRotate autoRotateSpeed={0.6} />
    </Canvas>
  );
}
