const paths = {
  sun: "M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4m11.2 11.2L19 19M5 19l1.4-1.4M17.6 6.4 19 5M16.5 12a4.5 4.5 0 1 1-9 0 4.5 4.5 0 1 1 9 0",
  moon: "M20.8 14.1A9.1 9.1 0 0 1 9.9 3.2a9 9 0 1 0 10.9 10.9Z",
  monitor: "M4 4h16a1.5 1.5 0 0 1 1.5 1.5v10A1.5 1.5 0 0 1 20 17H4a1.5 1.5 0 0 1-1.5-1.5v-10A1.5 1.5 0 0 1 4 4ZM12 17v3m-4 0h8",
  book: "M12 6q-4-3-10-1v14q6-2 10 1 4-3 10-1V5q-6-2-10 1Zm0 0v14",
  search: "M17.5 10.5a7 7 0 1 1-14 0 7 7 0 1 1 14 0Zm-2 5 5.5 5.5",
  link: "m10 7 2.5-2.5a5 5 0 0 1 7 7L17 14m-3 3-2.5 2.5a5 5 0 0 1-7-7L7 10m1.5 5.5 7-7",
  globe: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM2.5 12h19M12 2.5q-8 9.5 0 19 8-9.5 0-19Z",
  close: "m6 6 12 12M6 18 18 6",
  retry: "M3 4v6h6M3 10a9 9 0 1 1 .9 6",
  spinner: "M21 12a9 9 0 1 1-9-9",
  green: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0Zm-14 0 3 3 6-6",
  yellow: "M10.1 4.2a2.2 2.2 0 0 1 3.8 0L22 18a2 2 0 0 1-1.8 3H3.8A2 2 0 0 1 2 18ZM12 9v4m0 3.7v.1",
  red: "M8.2 2.5h7.6l5.7 5.7v7.6l-5.7 5.7H8.2l-5.7-5.7V8.2ZM8 12h8",
  gray: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM9 9a3 3 0 1 1 4.5 2.6Q12 12.4 12 14m0 3v.1",
  info: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM12 11v5m0-8.4v.1",
  clock: "M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM12 6.5V12l3.5 2",
  issue: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0Zm-8 0a1 1 0 1 1-2 0 1 1 0 1 1 2 0Z",
  comment: "M3 6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-6 4ZM8 9h8m-8 4h5",
  pull: "M7 5a2 2 0 1 1-4 0 2 2 0 1 1 4 0ZM5 7v10m2 2a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm14 0a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm-2-2V9q0-4-4-4h-3m3-3-3 3 3 3",
  review: "M3 6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-6 4Zm5 5 3 3 5-6",
  discussion: "M3 3h13v11H7l-4 3ZM8 18h9l4 3V8h-1",
  arrow: "M6 18 18 6M7 6h11v11",
  next: "M3 18v-4q0-5 5-5h12M15 4l5 5-5 5",
  layers: "m2 7 10-5 10 5-10 5Zm0 5 10 5 10-5M2 17l10 5 10-5",
  branch: "M8 5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0ZM5.5 8v8.5M8 19a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0ZM21 6a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0Zm-2.5 3c0 8-9 2-12 8",
};

export function Icon({ name, size = 20 }: { name: keyof typeof paths; size?: number }) {
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24"
      fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
      <path d={paths[name]} />
    </svg>
  );
}
