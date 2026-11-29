import { Color, MeshBasicMaterial, MeshStandardMaterial } from "three";

const SELECT_COLOR = "#38d3f5"; // UI accent for selection, never a machine state

/** Exponential smoothing factor for a frame of length dt (s) and time constant tau (s). */
export const ease = (dt: number, tau: number) => 1 - Math.exp(-dt / tau);

export type LookTarget = {
  tint: Color; // body colour for the current view mode
  state: Color; // status colour
  offline: boolean;
  pulse: boolean; // critical: beacon pulses
};

/**
 * The materials of one machine, and how they ease towards a target each frame.
 * Owned by one TwinMachine and disposed when it unmounts.
 */
export class MachineLook {
  readonly body = new MeshStandardMaterial({ color: "#5b6f94", metalness: 0.35, roughness: 0.5 });
  readonly dark = new MeshStandardMaterial({ color: "#2b364d", metalness: 0.4, roughness: 0.55 });
  readonly shaft = new MeshStandardMaterial({ color: "#9fb3d1", metalness: 0.85, roughness: 0.25 });
  readonly beacon = new MeshStandardMaterial({ color: "#222222", emissive: "#000000", roughness: 0.3 });
  readonly ring = new MeshBasicMaterial({ color: "#000000", transparent: true, opacity: 0.55 });
  readonly select = new MeshBasicMaterial({ color: SELECT_COLOR, transparent: true, opacity: 0.9 });

  private static readonly HOVER = new Color("#1b2a44");
  private static readonly BLACK = new Color("#000000");

  tick(dt: number, now: number, target: LookTarget, hovered: boolean): void {
    this.body.color.lerp(target.tint, ease(dt, 0.4));
    this.body.emissive.copy(hovered ? MachineLook.HOVER : MachineLook.BLACK);
    this.ring.color.lerp(target.state, ease(dt, 0.3));
    this.beacon.emissive.lerp(target.state, ease(dt, 0.3));
    this.beacon.emissiveIntensity = target.offline
      ? 0
      : target.pulse
        ? 1.2 + Math.sin(now * 6) * 0.8
        : 1.1;
  }

  dispose(): void {
    for (const m of [this.body, this.dark, this.shaft, this.beacon, this.ring, this.select]) {
      m.dispose();
    }
  }
}
