"use client";

import { type ThreeEvent, useFrame } from "@react-three/fiber";
import { memo, useEffect, useMemo, useRef, useState } from "react";
import { Color, type Group, type Mesh } from "three";

import { ease, type LookTarget, MachineLook } from "@/components/twin/machine-look";

import { MODEL_BY_TYPE } from "@/components/twin/models";
import type { AnomalyStatus, Limit, MachineSummary, MachineType, RiskLevel } from "@/lib/api";
import { STATE_COLOR } from "@/lib/status";
import {
  limitRatio,
  machineTint,
  shakeAmplitude,
  spinRate,
  type Placement,
  type ViewMode,
} from "@/lib/twin";

type Props = {
  machine: MachineSummary;
  limits: Partial<Record<string, Limit>> | undefined;
  risk?: RiskLevel;
  anomaly?: AnomalyStatus;
  placement: Placement;
  mode: ViewMode;
  selected: boolean;
  onSelect: (id: string) => void;
};

/**
 * One machine in the twin. Live data only changes *targets*; useFrame eases the scene
 * towards them, so updates are smooth and nothing is re-created when readings arrive.
 */
function TwinMachineImpl({
  machine,
  limits,
  risk,
  anomaly,
  placement,
  mode,
  selected,
  onSelect,
}: Props) {
  const spec = MODEL_BY_TYPE[machine.machine_type as MachineType] ?? MODEL_BY_TYPE.generic;
  const [hovered, setHovered] = useState(false);

  // Materials are owned here (one set per machine) and disposed on unmount.
  const mats = useMemo(() => new MachineLook(), []);
  useEffect(() => () => mats.dispose(), [mats]);

  // Targets derived from backend data (and the view mode).
  const vibrationRatio = limitRatio(machine.latest?.metrics.vibration_mm_s, limits?.vibration_mm_s);
  const offline = machine.state === "offline";
  const target = useRef<LookTarget & { spin: number; shake: number }>({
    tint: new Color(),
    state: new Color(),
    offline: false,
    pulse: false,
    spin: 0,
    shake: 0,
  });
  useEffect(() => {
    const t = target.current;
    t.tint.set(machineTint(mode, machine, limits, risk, anomaly));
    t.state.set(STATE_COLOR[machine.state]);
    t.offline = offline;
    t.pulse = machine.state === "critical";
    t.spin = offline ? 0 : spinRate(machine.latest?.metrics.rpm);
    t.shake = offline ? 0 : shakeAmplitude(vibrationRatio);
  }, [mode, machine, limits, risk, anomaly, offline, vibrationRatio]);

  const rotor = useRef<Group>(null);
  const body = useRef<Group>(null);
  const selectRing = useRef<Mesh>(null);
  const live = useRef({ spin: 0, shake: 0 });

  useFrame((clock, dt) => {
    const t = target.current;
    const l = live.current;
    const now = clock.clock.elapsedTime;
    // Colours ease towards their targets; the beacon pulses when critical, unlit offline.
    mats.tick(dt, now, t, hovered);
    // Spin and vibration ease towards live values (spin-up/run-down instead of jumps).
    l.spin += (t.spin - l.spin) * ease(dt, 1.2);
    l.shake += (t.shake - l.shake) * ease(dt, 0.5);
    if (rotor.current) rotor.current.rotation[spec.spinAxis] += l.spin * dt;
    if (body.current) {
      body.current.position.x = Math.sin(now * 47) * l.shake;
      body.current.position.z = Math.cos(now * 53) * l.shake;
    }
    if (selectRing.current) selectRing.current.rotation.z = now * 0.6;
  });

  const handleClick = (e: ThreeEvent<MouseEvent>) => {
    e.stopPropagation();
    onSelect(machine.id);
  };

  return (
    <group position={placement.position}>
      <group
        onClick={handleClick}
        onPointerOver={(e) => {
          e.stopPropagation();
          setHovered(true);
          document.body.style.cursor = "pointer";
        }}
        onPointerOut={() => {
          setHovered(false);
          document.body.style.cursor = "";
        }}
      >
        <group ref={body}>
          <spec.Model materials={mats} rotorRef={rotor} />
        </group>
        {/* Status beacon on a post */}
        <mesh position={[-1.55, 0.9, 0.62]} material={mats.dark}>
          <cylinderGeometry args={[0.025, 0.025, 1.6, 8]} />
        </mesh>
        <mesh position={[-1.55, 1.75, 0.62]} material={mats.beacon}>
          <sphereGeometry args={[0.11, 16, 16]} />
        </mesh>
      </group>

      {/* Status ring on the floor (state colour, subdued) */}
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.02, 0]} material={mats.ring}>
        <ringGeometry args={[1.95, 2.05, 64]} />
      </mesh>
      {/* Selection ring (UI accent, dashed by segments) */}
      {selected && (
        <mesh ref={selectRing} rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.03, 0]} material={mats.select}>
          <ringGeometry args={[2.12, 2.24, 48, 1, 0, Math.PI * 1.75]} />
        </mesh>
      )}

    </group>
  );
}

export const TwinMachine = memo(TwinMachineImpl);
