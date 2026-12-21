import { useReactFlow, useStore } from '@xyflow/react';

export default function CanvasControls() {
  const { zoomTo, fitView } = useReactFlow();
  const zoom = useStore((s) => s.transform[2]);
  const step = (d) => zoomTo(Math.round((zoom + d) * 100) / 100, { duration: 150 }); // min/max clamp comes from the props

  return (
    <div className="zoombar" role="group" aria-label="Canvas zoom controls">
      <button type="button" aria-label="Zoom out" onClick={() => step(-0.1)}>−</button>
      <button
        type="button"
        aria-label={`Zoom level ${Math.round(zoom * 100)} percent; reset to 100 percent`}
        title="Reset to 100%"
        onClick={() => zoomTo(1, { duration: 300 })}
      >
        {Math.round(zoom * 100)}%
      </button>
      <button type="button" aria-label="Zoom in" onClick={() => step(0.1)}>+</button>
      <button type="button" aria-label="Fit canvas to view" onClick={() => fitView({ padding: 0.2, maxZoom: 1, duration: 300 })}>Fit</button>
    </div>
  );
}