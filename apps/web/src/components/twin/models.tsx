"use client";

/**
 * Procedural 3D models, one per machine type, built from Three.js primitives (no external
 * assets). Each model:
 *  - stands on y = 0 and fits roughly in a 3.4 x 1.8 m footprint,
 *  - paints its main housing with `materials.body` (tinted by the twin's view mode),
 *  - puts whatever rotates (shaft, impeller, blades) inside `rotorRef`, which the twin
 *    spins at a speed derived from the live RPM.
 *
 * To add a machine type, write a model here, register it in MODEL_BY_TYPE, and add its
 * height to MODEL_HEIGHT and its zone to ZONES (lib/twin.ts).
 */

import type { RefObject } from "react";
import type { Group, Material } from "three";

import type { MachineType } from "@/lib/api";

export type ModelMaterials = { body: Material; dark: Material; shaft: Material };
export type ModelProps = { materials: ModelMaterials; rotorRef: RefObject<Group | null> };
type Vec3 = [number, number, number];

const HALF_PI = Math.PI / 2;

function Box({ size, position, material, shadow = true }: {
  size: Vec3;
  position: Vec3;
  material: Material;
  shadow?: boolean;
}) {
  return (
    <mesh position={position} material={material} castShadow={shadow} receiveShadow>
      <boxGeometry args={size} />
    </mesh>
  );
}

/** Cylinder lying along the x axis. */
function XCylinder({ radius, length, position, material, segments = 32 }: {
  radius: number;
  length: number;
  position: Vec3;
  material: Material;
  segments?: number;
}) {
  return (
    <mesh position={position} rotation={[0, 0, HALF_PI]} material={material} castShadow>
      <cylinderGeometry args={[radius, radius, length, segments]} />
    </mesh>
  );
}

function Skid({ material, length = 3.4, width = 1.3 }: { material: Material; length?: number; width?: number }) {
  return <Box size={[length, 0.14, width]} position={[0, 0.07, 0]} material={material} />;
}

/** End-suction centrifugal pump driven by a close-coupled motor, on a skid. */
export function PumpModel({ materials: m, rotorRef }: ModelProps) {
  const y = 0.62;
  return (
    <group>
      <Skid material={m.dark} />
      {/* Drive motor with cooling fins */}
      <XCylinder radius={0.42} length={1.3} position={[-0.95, y, 0]} material={m.body} />
      {Array.from({ length: 8 }, (_, i) => (
        <mesh key={i} position={[-1.5 + i * 0.15, y, 0]} rotation={[0, HALF_PI, 0]} material={m.dark}>
          <torusGeometry args={[0.44, 0.018, 6, 32]} />
        </mesh>
      ))}
      <Box size={[0.18, 0.48, 0.5]} position={[-0.95, 0.27, 0]} material={m.dark} />
      {/* Shaft + coupling (rotates) */}
      <group ref={rotorRef} position={[0.05, y, 0]}>
        <XCylinder radius={0.07} length={0.62} position={[0, 0, 0]} material={m.shaft} />
        <XCylinder radius={0.17} length={0.12} position={[0, 0, 0]} material={m.shaft} segments={6} />
      </group>
      {/* Volute casing */}
      <mesh position={[0.85, y, 0]} rotation={[HALF_PI, 0, 0]} material={m.body} castShadow>
        <cylinderGeometry args={[0.55, 0.55, 0.46, 40]} />
      </mesh>
      <Box size={[0.3, 0.42, 0.5]} position={[0.85, 0.27, 0]} material={m.dark} />
      {/* Discharge (up) and suction (end) branches with flanges */}
      <mesh position={[0.85, 1.4, 0]} material={m.dark} castShadow>
        <cylinderGeometry args={[0.14, 0.14, 0.75, 20]} />
      </mesh>
      <mesh position={[0.85, 1.78, 0]} material={m.dark}>
        <cylinderGeometry args={[0.22, 0.22, 0.05, 20]} />
      </mesh>
      <XCylinder radius={0.16} length={0.7} position={[1.45, y, 0]} material={m.dark} segments={20} />
      <XCylinder radius={0.25} length={0.05} position={[1.8, y, 0]} material={m.dark} segments={20} />
    </group>
  );
}

/** Horizontal foot-mounted induction motor with fan cowl and terminal box. */
export function MotorModel({ materials: m, rotorRef }: ModelProps) {
  const y = 0.78;
  const ribs = 12;
  return (
    <group>
      <Skid material={m.dark} length={2.8} />
      <XCylinder radius={0.58} length={1.8} position={[-0.15, y, 0]} material={m.body} segments={40} />
      {/* Longitudinal cooling ribs */}
      {Array.from({ length: ribs }, (_, i) => {
        const a = (i / ribs) * Math.PI * 2;
        return (
          <Box
            key={i}
            size={[1.7, 0.06, 0.06]}
            position={[-0.15, y + Math.sin(a) * 0.6, Math.cos(a) * 0.6]}
            material={m.dark}
            shadow={false}
          />
        );
      })}
      {/* Fan cowl (non-drive end) */}
      <XCylinder radius={0.6} length={0.32} position={[-1.2, y, 0]} material={m.dark} segments={40} />
      {/* Terminal box */}
      <Box size={[0.45, 0.3, 0.42]} position={[-0.1, y + 0.72, 0]} material={m.body} />
      {/* Feet */}
      <Box size={[0.25, 0.3, 1.0]} position={[-0.8, 0.29, 0]} material={m.dark} />
      <Box size={[0.25, 0.3, 1.0]} position={[0.5, 0.29, 0]} material={m.dark} />
      {/* Drive shaft with coupling half (rotates) */}
      <group ref={rotorRef} position={[1.05, y, 0]}>
        <XCylinder radius={0.09} length={0.55} position={[0, 0, 0]} material={m.shaft} />
        <XCylinder radius={0.26} length={0.16} position={[0.25, 0, 0]} material={m.shaft} segments={8} />
      </group>
    </group>
  );
}

/** Packaged rotary-screw air compressor with an air receiver and a roof cooling fan. */
export function CompressorModel({ materials: m, rotorRef }: ModelProps) {
  return (
    <group>
      <Skid material={m.dark} length={3.4} width={1.5} />
      {/* Acoustic enclosure with louvres */}
      <Box size={[2.0, 1.55, 1.25]} position={[-0.55, 0.92, 0]} material={m.body} />
      {Array.from({ length: 5 }, (_, i) => (
        <Box
          key={i}
          size={[1.4, 0.05, 0.02]}
          position={[-0.55, 0.55 + i * 0.16, 0.635]}
          material={m.dark}
          shadow={false}
        />
      ))}
      {/* Roof cooler fan (rotates about the vertical axis) */}
      <mesh position={[-0.55, 1.72, 0]} material={m.dark}>
        <cylinderGeometry args={[0.46, 0.46, 0.06, 32]} />
      </mesh>
      <group ref={rotorRef} position={[-0.55, 1.78, 0]}>
        {Array.from({ length: 5 }, (_, i) => (
          <mesh key={i} rotation={[0, (i / 5) * Math.PI * 2, 0.25]} position={[0, 0, 0]} material={m.shaft}>
            <boxGeometry args={[0.8, 0.02, 0.12]} />
          </mesh>
        ))}
      </group>
      {/* Vertical air receiver */}
      <mesh position={[1.15, 1.05, 0]} material={m.dark} castShadow>
        <capsuleGeometry args={[0.38, 1.1, 8, 24]} />
      </mesh>
      {/* Discharge pipe from enclosure to receiver */}
      <XCylinder radius={0.07} length={0.85} position={[0.68, 1.45, 0]} material={m.shaft} segments={12} />
    </group>
  );
}

/** Axial-flow industrial fan: cylindrical casing, rotating impeller, motor on a pedestal. */
export function FanModel({ materials: m, rotorRef }: ModelProps) {
  const y = 1.05;
  return (
    <group>
      <Skid material={m.dark} length={2.6} width={1.6} />
      {/* Casing: open cylinder along x */}
      <mesh position={[0.1, y, 0]} rotation={[0, 0, HALF_PI]} material={m.body} castShadow>
        <cylinderGeometry args={[0.85, 0.85, 1.0, 48, 1, true]} />
      </mesh>
      <mesh position={[0.6, y, 0]} rotation={[0, HALF_PI, 0]} material={m.dark}>
        <torusGeometry args={[0.86, 0.04, 8, 48]} />
      </mesh>
      <mesh position={[-0.4, y, 0]} rotation={[0, HALF_PI, 0]} material={m.dark}>
        <torusGeometry args={[0.86, 0.04, 8, 48]} />
      </mesh>
      {/* Support legs */}
      <Box size={[0.12, 0.65, 1.3]} position={[-0.3, 0.45, 0]} material={m.dark} />
      <Box size={[0.12, 0.65, 1.3]} position={[0.5, 0.45, 0]} material={m.dark} />
      {/* Impeller: hub + blades (rotates about x) */}
      <group ref={rotorRef} position={[0.1, y, 0]}>
        <XCylinder radius={0.18} length={0.3} position={[0, 0, 0]} material={m.shaft} segments={20} />
        {Array.from({ length: 6 }, (_, i) => (
          <group key={i} rotation={[(i / 6) * Math.PI * 2, 0, 0]}>
            <mesh position={[0, 0.46, 0]} rotation={[0.35, 0, 0]} material={m.shaft}>
              <boxGeometry args={[0.05, 0.6, 0.26]} />
            </mesh>
          </group>
        ))}
      </group>
      {/* Drive motor behind the casing */}
      <XCylinder radius={0.3} length={0.7} position={[-0.95, y, 0]} material={m.dark} />
    </group>
  );
}

/** Parallel-shaft gearbox: split casing, slow output shaft with coupling, fast input shaft. */
export function GearboxModel({ materials: m, rotorRef }: ModelProps) {
  return (
    <group>
      <Skid material={m.dark} length={3.0} width={1.4} />
      {/* Lower and upper casing halves with a split flange */}
      <Box size={[1.8, 0.75, 1.1]} position={[0, 0.53, 0]} material={m.body} />
      <Box size={[1.95, 0.06, 1.22]} position={[0, 0.93, 0]} material={m.dark} />
      <Box size={[1.6, 0.55, 0.95]} position={[0.05, 1.24, 0]} material={m.body} />
      {/* Cooling fins and breather */}
      {Array.from({ length: 6 }, (_, i) => (
        <Box
          key={i}
          size={[0.05, 0.12, 0.85]}
          position={[-0.55 + i * 0.22, 1.57, 0]}
          material={m.dark}
          shadow={false}
        />
      ))}
      <mesh position={[0.6, 1.6, 0.3]} material={m.dark}>
        <cylinderGeometry args={[0.05, 0.05, 0.2, 12]} />
      </mesh>
      {/* Input shaft (high speed, small) */}
      <XCylinder radius={0.06} length={0.45} position={[-1.1, 1.2, 0.2]} material={m.shaft} segments={12} />
      {/* Output shaft (low speed, large) + coupling disc (rotates) */}
      <group ref={rotorRef} position={[1.2, 0.6, 0]}>
        <XCylinder radius={0.13} length={0.6} position={[0, 0, 0]} material={m.shaft} />
        <XCylinder radius={0.38} length={0.12} position={[0.3, 0, 0]} material={m.shaft} segments={10} />
      </group>
    </group>
  );
}

/** Fallback for machine types without a dedicated model. */
export function GenericModel({ materials: m, rotorRef }: ModelProps) {
  return (
    <group>
      <Skid material={m.dark} length={2.4} />
      <Box size={[1.8, 1.1, 1.1]} position={[0, 0.7, 0]} material={m.body} />
      <group ref={rotorRef} position={[1.05, 0.7, 0]}>
        <XCylinder radius={0.08} length={0.4} position={[0, 0, 0]} material={m.shaft} />
      </group>
    </group>
  );
}

export type ModelSpec = {
  Model: (p: ModelProps) => React.JSX.Element;
  /** Axis the rotor turns about. Label heights live in MODEL_HEIGHT (lib/twin.ts). */
  spinAxis: "x" | "y";
};

export const MODEL_BY_TYPE: Record<MachineType | "generic", ModelSpec> = {
  pump: { Model: PumpModel, spinAxis: "x" },
  motor: { Model: MotorModel, spinAxis: "x" },
  compressor: { Model: CompressorModel, spinAxis: "y" }, // roof cooler fan
  fan: { Model: FanModel, spinAxis: "x" },
  gearbox: { Model: GearboxModel, spinAxis: "x" },
  generic: { Model: GenericModel, spinAxis: "x" },
};
