def result_text(result):
    if not result.get('detections'):
        return {'insufficient_visual_detail':'Detail gambar kurang',
                'presence_rejected':'Tebu tidak terkonfirmasi'}.get(result.get('frame_status'),'Tebu tidak terdeteksi')
    age=result.get('age')
    if not age or not age.get('accepted') or age.get('mature') is None:
        return 'Tebu terdeteksi — umur belum yakin'
    return ('Matang (>1 tahun)' if age['mature'] else 'Belum matang (<1 tahun)')+f" — {result['count']} kotak tebu"
