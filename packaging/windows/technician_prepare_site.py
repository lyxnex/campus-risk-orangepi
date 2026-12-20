"""Generate one customer's pre-paired center and board configs before delivery."""

import argparse
import ipaddress
import json
from pathlib import Path
import re
import secrets


ROOT = Path(__file__).resolve().parent
POLICY = 'rbt3_profanity_anger0610_semantic095_then_qwen35_2b_clean_v2_q8'


def write_new(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--center-host', required=True,
                        help='Customer tailnet MagicDNS name or stable Tailscale IPv4')
    parser.add_argument('--device-id', action='append', required=True)
    parser.add_argument('--board-ip', action='append', required=True,
                        help='Repeat in the same order as --device-id')
    parser.add_argument('--board-output', required=True, type=Path,
                        help='Technician-only folder for board pairing files')
    parser.add_argument('--radar', nargs=3, action='append', default=[],
                        metavar=('VOICE_DEVICE', 'RADAR_DEVICE', 'SITE_ID'),
                        help='Pair radar on the same board as VOICE_DEVICE, e.g. opi5pro-02 orangepi-2 site-2')
    args = parser.parse_args()
    host = args.center_host.strip()
    if not re.fullmatch(r'[A-Za-z0-9.-]+', host) or host in {'localhost', '127.0.0.1', '0.0.0.0'}:
        parser.error('Use a host name or address reachable from boards')
    ids = args.device_id
    if len(set(ids)) != len(ids) or not all(re.fullmatch(r'[A-Za-z0-9_-]{1,64}', x) for x in ids):
        parser.error('Device IDs must be unique and use letters, digits, _ or -')
    if len(args.board_ip) != len(ids):
        parser.error('Supply one board Tailscale IPv4 for each device ID')
    try:
        board_ips = [str(ipaddress.IPv4Address(x)) for x in args.board_ip]
    except ipaddress.AddressValueError as exc:
        parser.error(str(exc))
    if len(set(board_ips)) != len(board_ips) or any(
            ipaddress.IPv4Address(x) not in ipaddress.IPv4Network('100.64.0.0/10')
            for x in board_ips):
        parser.error('Board IPs must be distinct Tailscale IPv4 addresses')
    center_path = ROOT / 'site' / 'center_config.json'
    pairing_dir = args.board_output.resolve()
    if pairing_dir == ROOT or ROOT in pairing_dir.parents:
        parser.error('Store board pairing files outside the Windows package')
    pairing_paths = [pairing_dir / f'{x}.json' for x in ids]
    radars = []
    radar_outputs = {}
    locations = {'audio': {}, 'radar': {}}
    radar_dir = ROOT / 'site' / 'radar'
    for voice, device, site in args.radar:
        if (voice not in ids or voice in locations['audio'] or
                not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', device) or device in locations['radar'] or
                not re.fullmatch(r'site-[1-9][0-9]{0,3}', site)):
            parser.error('Each radar needs a unique valid device ID, known voice board and site-N')
        aliases = ['orangepi5pro-radar'] if device == 'orangepi-2' and site == 'site-2' else []
        token_name = site + '.token'
        if token_name in radar_outputs:
            parser.error('Each radar needs its own site-N')
        radars.append(dict(device_id=device, site_id=site, ip=board_ips[ids.index(voice)],
                           token_file=token_name, legacy_device_ids=aliases))
        radar_outputs[token_name] = secrets.token_hex(32)
        location = dict(room_id=site, site_id=site)
        locations['audio'][voice] = location
        for name in [device, *aliases]:
            if name in locations['radar']:
                parser.error('Repeated radar device ID or alias')
            locations['radar'][name] = location
    paths = [center_path, ROOT / 'site' / 'site_manifest.json', *pairing_paths]
    if radars:
        paths += [radar_dir, pairing_dir / 'radar']
    if any(path.exists() for path in paths):
        parser.error('Existing site or pairing files preserved; choose an empty output')

    token = secrets.token_urlsafe(48)
    center = json.loads((ROOT / 'app/config/center.example.json').read_text(encoding='utf-8'))
    center.update(token=token, allowed_devices=ids, web_password_hash=None,
                  list_decision_policy=POLICY)
    if radars:
        center['multimodal'] = dict(locations=locations, nearby_seconds=2,
                                    formal_labels_enabled=False, trusted_timestamp_qualities=[])
    board_template = json.loads((ROOT / 'app/config/edge.example.json').read_text(encoding='utf-8'))
    boards = []
    for device in ids:
        suffix = device.rsplit('-', 1)[-1]
        scene = suffix if suffix.isdigit() else device
        board = dict(board_template)
        board.update(device_id=device, scene_id=f'scene-{scene}',
                     scene_name=f'采集点{int(scene) if scene.isdigit() else scene}',
                     center_url=f'http://{host}:8765', token=token,
                     state_dir=f'/home/orangepi/campus-risk/deployment_data_site_{device}',
                     decision_policy=POLICY, gate_threshold=.610)
        boards.append(board)
    write_new(center_path, center)
    write_new(ROOT / 'site' / 'site_manifest.json',
              {'center_host': host, 'device_ids': ids, 'board_ips': board_ips})
    for path, board in zip(pairing_paths, boards):
        write_new(path, board)
    if radars:
        write_new(radar_dir / 'boards.json', radars)
        for name, radar_token in radar_outputs.items():
            for folder in (radar_dir, pairing_dir / 'radar'):
                folder.mkdir(parents=True, exist_ok=True)
                with (folder / name).open('x', encoding='ascii') as stream:
                    stream.write(radar_token + '\n')
    print(f'SITE_PREPARED center={center_path} boards={len(boards)}')
    print('Bind each board pairing file to its own ESP USB serial port, install it on that board,')
    print('and remove technician-only pairing files from the customer package.')


if __name__ == '__main__':
    main()
