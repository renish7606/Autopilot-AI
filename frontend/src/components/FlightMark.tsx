/** Local vector artwork keeps the dashboard independent of external assets. */
export default function FlightMark({ hero = false }: { hero?: boolean }) {
  const id = hero ? "flight" : "brand";
  return <svg viewBox={hero ? "0 0 720 142" : "0 0 100 100"} className={id} fill="none" aria-hidden="true">
    <defs>
      <linearGradient id={id + "-wing"} x1="0" y1="0" x2="1" y2="1">
        <stop stopColor="#e6faff"/><stop offset=".45" stopColor="#8bccff"/><stop offset="1" stopColor="#337dff"/>
      </linearGradient>
      <linearGradient id={id + "-body"} x1="0" y1="0" x2=".85" y2=".8">
        <stop stopColor="#a4e4ff"/><stop offset=".54" stopColor="#528fff"/><stop offset="1" stopColor="#204bec"/>
      </linearGradient>
      {hero && <linearGradient id="trail">
        <stop stopColor="#458fff" stopOpacity="0"/><stop offset="1" stopColor="#72baff"/>
      </linearGradient>}
    </defs>
    {hero && <>
      <path d="M24 108C92 45 189 122 242 99C278 83 246 59 234 82C217 115 278 141 334 93" stroke="url(#trail)" strokeDasharray="4 6" strokeWidth="1.6" strokeLinecap="round"/>
      {[ [177,60,3], [260,35,5], [302,72,2], [441,40,4], [471,94,6], [546,60,2] ].map(([x,y,s]) =>
        <path key={x} transform={"translate("+x+" "+y+") scale("+s/6+")"} d="M0 -7 Q1 -1 6 0 Q1 1 0 7 Q-1 1 -6 0 Q-1 -1 0 -7" fill="#94caff"/>)}
      {[[139,93],[222,42],[278,91],[310,23],[416,108],[466,57],[508,80],[579,100],[384,15]].map(([x,y]) =>
        <circle key={x} cx={x} cy={y} r="1.6" fill="#528ffa"/>)}
    </>}
    <g transform={hero ? "translate(305 17) scale(1.06)" : undefined}>
      <path d="M4 40L96 6 33 55Z" fill={"url(#"+id+"-wing)"}/>
      <path d="M33 55L96 6 40 89Z" fill="#1851c9"/>
      <path d="M40 89L47 60 62 72Z" fill="#73b2ff"/>
      <path d="M96 6L47 60 77 84Z" fill={"url(#"+id+"-body)"}/>
      <path d="M96 6L47 60 40 89 39 69Z" fill="#397af4"/>
      <path d="M4 40L96 6 47 60 77 84" stroke="#d1ecff" strokeOpacity=".65" strokeWidth="1" strokeLinejoin="round"/>
    </g>
  </svg>;
}
