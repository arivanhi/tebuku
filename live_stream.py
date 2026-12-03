import subprocess
import socket
import time
import shutil

def get_ip_address():
    """Fungsi untuk mendapatkan IP Address lokal Raspberry Pi"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('8.8.8.8', 80))
        ip = s.getsockname()[0]
    except Exception:
        ip = '127.0.0.1'
    finally:
        s.close()
    return ip

def get_camera_command(app_type):
    """Mendeteksi command kamera yang tersedia (rpicam vs libcamera)"""
    if shutil.which(f'rpicam-{app_type}'):
        return f'rpicam-{app_type}'
    elif shutil.which(f'libcamera-{app_type}'):
        return f'libcamera-{app_type}'
    return None

def main():
    ip = get_ip_address()
    port = 8000
    
    cmd_vid = get_camera_command('vid')
    
    if not cmd_vid:
        print("❌ Error: Perintah kamera (rpicam-vid atau libcamera-vid) tidak ditemukan.")
        print("Pastikan Anda menggunakan OS yang kompatibel dengan Camera Module 3.")
        return

    print("=== Raspberry Pi Camera Module 3 Live Stream ===")
    print("Memulai H.264 video stream...")
    print(f"Menggunakan perintah: {cmd_vid}")
    print("\n" + "="*50)
    print("🖥️  CARA MELIHAT STREAM:")
    print("1. Pastikan komputer/HP Anda berada di jaringan WiFi yang sama dengan Raspberry Pi")
    print("2. Buka aplikasi VLC Media Player")
    print("3. Pilih menu 'Media' -> 'Open Network Stream' (atau Ctrl+N)")
    print(f"4. Masukkan URL berikut: tcp/h264://{ip}:{port}/")
    print("5. Klik 'Play'")
    print("="*50 + "\n")
    print("Tekan Ctrl+C untuk menghentikan stream.")
    
    try:
        while True:
            print(f"\nMenunggu koneksi VLC di tcp/h264://{ip}:{port}/ ...")
            subprocess.run([
                cmd_vid, 
                '-n',                # --nopreview agar tidak membuka jendela di layar Pi
                '-t', '0', 
                '--inline', 
                '--listen', 
                '-o', f'tcp://0.0.0.0:{port}',
                '--width', '1280',    
                '--height', '720',
                '--framerate', '30'   
            ])
            print("\nKoneksi VLC terputus (Broken pipe). Menyiapkan ulang stream...")
            time.sleep(1)

    except KeyboardInterrupt:
        print("\n✅ Stream berhasil dihentikan.")
    except Exception as e:
        print(f"\n❌ Terjadi kesalahan: {e}")

if __name__ == "__main__":
    main()
