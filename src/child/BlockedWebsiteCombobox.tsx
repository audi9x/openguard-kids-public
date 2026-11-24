import { useId, useState, type KeyboardEvent } from 'react';
import { LiquidTextField } from '@liquefy-ui/react';
import { ChevronDown } from 'lucide-react';
import './blocked-website.css';

interface Props {
  value: string;
  onChange(value: string): void;
  suggestions: string[];
  demo: boolean;
  invalid: boolean;
}

export default function BlockedWebsiteCombobox({ value, onChange, suggestions, demo, invalid }: Props) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const options = suggestions.filter(domain => domain.includes(value.trim().toLowerCase())).slice(0, 5);
  const expanded = open && suggestions.length > 0;
  const selected = active >= 0 ? options[active] : undefined;
  function choose(domain: string) { onChange(domain); setOpen(false); setActive(-1); }
  function keyboard(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === 'Escape') { setOpen(false); setActive(-1); return; }
    if (event.key === 'Tab') { setOpen(false); setActive(-1); return; }
    if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && suggestions.length) {
      event.preventDefault();
      setOpen(true);
      setActive(current => options.length ? event.key === 'ArrowDown' ? (current + 1) % options.length : (current <= 0 ? options.length : current) - 1 : -1);
    }
    if (event.key === 'Enter' && expanded && selected) { event.preventDefault(); choose(selected); }
  }
  return <div className="child-website-combobox" onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) { setOpen(false); setActive(-1); } }}>
    <LiquidTextField
      className="child-request-input" label="Địa chỉ website" placeholder={suggestions.length ? 'Chọn hoặc nhập tên miền' : 'Ví dụ: wikipedia.org'}
      role="combobox" aria-autocomplete="list" aria-expanded={expanded} aria-controls={expanded ? `${id}-list` : undefined}
      aria-activedescendant={expanded && selected ? `${id}-option-${active}` : undefined} aria-describedby={`${id}-hint`} aria-invalid={invalid}
      value={value} maxLength={160} autoCapitalize="none" autoComplete="off" spellCheck={false}
      onChange={event => { onChange(event.currentTarget.value); setOpen(true); setActive(-1); }}
      onFocus={() => setOpen(true)} onKeyDown={keyboard}
      endAdornment={suggestions.length ? <button className="child-website-toggle" type="button" tabIndex={-1} aria-label={expanded ? 'Đóng gợi ý website' : 'Mở gợi ý website'} onMouseDown={event => event.preventDefault()} onClick={() => { setOpen(current => !current); setActive(-1); }}><ChevronDown size={15} /></button> : undefined}
    />
    <span id={`${id}-hint`} className="child-website-data-hint">{suggestions.length ? demo ? 'Website bị chặn trong bản demo.' : 'Website bị chặn gần đây trên máy này.' : 'Chưa có dữ liệu bị chặn. Con có thể tự nhập.'}</span>
    {expanded && <div className="child-website-popup">
      <div className="child-website-popup-label">{demo ? 'Bị chặn trong bản demo' : 'Gần đây bị chặn'}</div>
      <ul id={`${id}-list`} role="listbox" aria-label="Website bị chặn gần đây">
        {options.map((domain, index) => <li id={`${id}-option-${index}`} key={domain} role="option" aria-selected={active === index} onMouseDown={event => event.preventDefault()} onClick={() => choose(domain)}>{domain}</li>)}
      </ul>
      {!options.length && <p className="child-website-no-match">Không có gợi ý phù hợp. Con có thể tự nhập.</p>}
    </div>}
  </div>;
}
