export default function KidMascot({ kind }) {
  const water = kind === "Blastoise";
  return (
    <svg viewBox="0 0 180 150" width="112" height="94" role="img" aria-label={kind} style={{ flexShrink: 0 }}>
      {water ? <>
        <ellipse cx="92" cy="91" rx="48" ry="42" fill="#765038" stroke="#442e27" strokeWidth="4" />
        <path d="M49 73L25 20L41 13L67 68M113 68L139 13L155 20L132 78" fill="#a4b5c2" stroke="#3f5365" strokeWidth="5" strokeLinejoin="round" />
        <path d="M25 20L41 13M139 13L155 20" stroke="#26384b" strokeWidth="9" />
        <ellipse cx="90" cy="99" rx="35" ry="36" fill="#e9d6a1" stroke="#574a31" strokeWidth="3" />
        <path d="M60 89H120M57 104H123M67 119H114" stroke="#b9a677" strokeWidth="3" />
        <path d="M55 78Q25 75 24 108L45 111L63 93M125 78Q154 75 156 108L135 111L118 93M65 123L45 139H76L83 127M109 123L102 139H134L121 123" fill="#438fbc" stroke="#275479" strokeWidth="4" strokeLinejoin="round" />
        <path d="M59 47L54 28L72 37Q92 23 110 37L126 28L122 50Q127 76 91 82Q55 76 59 47" fill="#529fca" stroke="#275479" strokeWidth="4" />
        <path d="M65 49L80 53L68 58M116 49L101 53L113 58" fill="white" stroke="#275479" strokeWidth="2" />
        <path d="M77 68Q91 75 105 68" fill="none" stroke="#275479" strokeWidth="3" strokeLinecap="round" />
      </> : <>
        <path d="M62 76L78 24H103L119 79" fill="#795a37" stroke="#3f5030" strokeWidth="4" />
        <path d="M87 65Q38 31 17 66L59 87L35 101L89 89L142 104L124 83L163 62Q126 34 87 65" fill="#45994f" stroke="#28613f" strokeWidth="3" />
        <path d="M88 28Q49 -9 44 23Q6 22 29 43Q22 68 64 52Q81 74 95 53Q137 72 147 45Q172 22 129 21Q120 -9 88 28" fill="#ea7187" stroke="#a64164" strokeWidth="4" />
        <ellipse cx="89" cy="35" rx="26" ry="15" fill="#f5d572" stroke="#ae823e" strokeWidth="3" />
        <path d="M43 97Q27 125 38 136H63L71 118M116 116L123 136H148Q153 115 135 94" fill="#429c94" stroke="#276660" strokeWidth="4" />
        <ellipse cx="91" cy="101" rx="54" ry="31" fill="#55b2a4" stroke="#276660" strokeWidth="4" />
        <path d="M48 94L49 74L68 84M112 84L133 74L133 95" fill="#55b2a4" stroke="#276660" strokeWidth="4" />
        <path d="M52 97L73 102L56 109M129 97L108 102L126 109" fill="#fbe8e1" stroke="#276660" strokeWidth="2" />
        <path d="M73 118Q90 125 109 117" fill="none" stroke="#276660" strokeWidth="3" strokeLinecap="round" />
        <path d="M76 88L83 80L89 90M98 88L104 79L109 91" fill="#268476" />
      </>}
    </svg>
  );
}
