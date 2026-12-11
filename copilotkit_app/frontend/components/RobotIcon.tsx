/** The assistant's smiling robot, used on the chat launcher buttons. */
export function RobotIcon({ className }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 32 32" aria-hidden="true">
      {/* antenna */}
      <path className="fa-bot-line" d="M16 4.5v3.5" />
      <circle className="fa-bot-tip" cx="16" cy="3.6" r="1.9" />
      {/* ears */}
      <rect className="fa-bot-fill" x="3.4" y="14" width="2.6" height="6" rx="1.3" />
      <rect className="fa-bot-fill" x="26" y="14" width="2.6" height="6" rx="1.3" />
      {/* head */}
      <rect className="fa-bot-head" x="6.5" y="8.5" width="19" height="16.5" rx="6" />
      {/* eyes */}
      <circle className="fa-bot-eye" cx="12.3" cy="15.4" r="1.9" />
      <circle className="fa-bot-eye" cx="19.7" cy="15.4" r="1.9" />
      {/* smile */}
      <path className="fa-bot-smile" d="M12.4 19.6q3.6 3 7.2 0" />
    </svg>
  );
}
