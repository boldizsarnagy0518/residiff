export XDG_DATA_HOME=/work/xdg PYTHONPATH=/work
mkdir -p $XDG_DATA_HOME/powerplantmatching/data/in
cp /opsd/*.csv $XDG_DATA_HOME/powerplantmatching/data/in/
python /steps/plants.py
