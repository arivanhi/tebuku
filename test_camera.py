import subprocess
import time
import os
import shutil

def get_camera_command(app_type):
    """
    Mendeteksi command kamera yang tersedia. 
    OS Raspberry Pi terbaru (Bookworm) menggunakan 'rpicam-apps', 
    sedangkan OS sebelumnya (Bullseye) menggunakan 'libcamera-apps'.
    """
    if shutil.which(f'rpicam-{app_type}'):
        return f'rpicam-{app_type}'
    elif shutil.which(f'libcamera-{app_type}'):
        return f'libcamera-{app_type}'
    return None

def main():
    print("=== Raspberry Pi Camera Module 3 Test ===")
    print("Memulai test kamera...")
    
    cmd_jpeg = get_camera_command('jpeg')
    
    if not cmd_jpeg:
        print("❌ Error: Perintah kamera (rpicam-jpeg atau libcamera-jpeg) tidak ditemukan.")
        print("Pastikan OS Anda mendukung libcamera dan Camera Module 3 sudah diaktifkan.")
        return

    # Path untuk menyimpan gambar
    output_file = "test_photo.jpg"
    
    try:
        print(f"Menggunakan perintah: {cmd_jpeg}")
        print(f"Menjalankan kamera dan mengambil gambar ({output_file})...")
        print("Mohon tunggu sekitar 2 detik untuk pemanasan sensor...")
        
        result = subprocess.run(
            [cmd_jpeg, '-n', '-o', output_file, '-t', '2000'],
            capture_output=True,
            text=True
        )
        
        if result.returncode == 0:
            print(f"✅ Test berhasil! Gambar telah disimpan sebagai '{output_file}'")
            if os.path.exists(output_file):
                print(f"Ukuran file: {os.path.getsize(output_file)} bytes")
        else:
            print("❌ Test gagal. Output error:")
            print(result.stderr)
            print("Pastikan kabel kamera terpasang dengan benar dan tidak ada aplikasi lain yang menggunakan kamera.")
            
    except Exception as e:
        print(f"❌ Terjadi kesalahan: {e}")

if __name__ == "__main__":
    main()
