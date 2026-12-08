資料庫備份（正式版 WSL）—— 2026-12-08 修改
==========================================

為甚麼要改
----------
舊版只把備份寫到 C:\fireboard_backup（WSL 的 /mnt/c）。
2026-12-08 發現 WSL 讀寫 C: 時出現 Input/output error，每小時的備份因此靜靜地全部失敗。

新做法
------
  1. 先寫入 WSL 自己的磁碟：/var/backups/fireboard/daily（及 monthly）
     即使 C: 讀不到，備份仍然成功。
  2. 再複製一份到 C:\fireboard_backup（daily、monthly）。
     C: 讀寫不到時，自動重新掛載 C: 一次；仍然失敗就在 log 寫 [WARNING]。
     C: 恢復後，下一次備份會自動補回期間缺少的檔案。
  3. log：/var/backups/fireboard/backup.log（完整）
          C:\fireboard_backup\backup.log（C: 正常時，同樣的內容）
  4. 結束代碼：0 = 正常；1 = 備份失敗；2 = 備份成功，但沒有複製到 C:
  5. 備份檔只有 root 可讀（含價錢資料）。

cloud_backup_fireboard.sh（Google Drive）改為從 /var/backups/fireboard 上載。
cron 不用改（路徑相同）。

安裝（WSL）
-----------
1. 先確認 C: 正常：
     ls /mnt/c/fireboard_backup

2. 複製新版腳本（測試版 C:\fireboard 已解壓這個 zip）：
     cd /mnt/c/fireboard
     sudo rsync -av --relative backup_fireboard.sh cloud_backup_fireboard.sh README_backup.txt README_cloud_backup.txt /opt/fireboard/
     sudo chmod 755 /opt/fireboard/backup_fireboard.sh
     sudo chmod 700 /opt/fireboard/cloud_backup_fireboard.sh

3. 把 C: 現有的備份複製到 WSL 磁碟（保留舊的歷史，只需做一次）：
     sudo mkdir -p /var/backups/fireboard/daily /var/backups/fireboard/monthly
     sudo cp -p /mnt/c/fireboard_backup/daily/fireboard-*.dump /var/backups/fireboard/daily/
     sudo cp -p /mnt/c/fireboard_backup/monthly/fireboard-*.dump /var/backups/fireboard/monthly/
     sudo chmod 700 /var/backups/fireboard

4. 手動執行一次：
     sudo /opt/fireboard/backup_fireboard.sh; echo "exit=$?"
     sudo tail -n 5 /var/backups/fireboard/backup.log
   應該見到 exit=0，log 最後有 [OK]、Copied to /mnt/c/fireboard_backup/daily、Done.

5. 確認 cron 仍然存在：
     sudo crontab -l
   應該見到  5 * * * * /opt/fireboard/backup_fireboard.sh

日常檢查
--------
  sudo tail /var/backups/fireboard/backup.log
  出現 [WARNING] ... still not working：C: 的連接壞了，備份仍在 WSL 磁碟。
  修復：PowerShell 執行 wsl --shutdown（網站停一至兩分鐘），再 wsl -d ubuntu --cd ~ 。

還原
----
  和以前一樣，只是檔案在 /var/backups/fireboard/daily：
    cd /opt/fireboard
    sudo docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' < /var/backups/fireboard/daily/<檔名>
    sudo docker compose restart web

注意
----
  WSL 磁碟的備份和網站在同一個虛擬磁碟（ext4.vhdx）。如果 WSL 整個損壞，
  就要靠 C:\fireboard_backup 或 Google Drive 的副本，所以 C: 的 [WARNING] 不能長期不理。
