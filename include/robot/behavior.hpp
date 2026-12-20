#pragma once

#include "robot/interaction.hpp"

namespace robot {

enum class Activity { Idle, Work, Study, Game, Rest };
enum class Mood { Neutral, Curious, Puzzled };
enum class Courtesy { Normal, Quiet, Dnd };
enum class Motion { Still, Turn, Nod, Shake, Track, Rest };

// Abstract, bounded intent. A hardware adapter supplies its own angles,
// velocity limits and end stops. No wheel, servo or GPIO is driven here.
struct Pose {
    int gazeX = 0;          // -100 left .. 100 right
    int gazeY = 0;          // -100 up .. 100 down
    int openness = 100;     // 0 closed .. 100 open
    int tilt = 0;           // degrees, -15 .. 15
    int nod = 0;            // -100 .. 100
    bool drowsy = false;
    Mood mood = Mood::Neutral;
    Motion motion = Motion::Still;
};

const char* motionName(Motion motion);
const char* activityName(Activity activity);

class Behavior {
public:
    void courtesy(Courtesy value) { courtesy_ = value; }
    bool dnd() const { return courtesy_ == Courtesy::Dnd; }
    void interval(uint32_t ms) { if (ms >= 1000 && ms <= 30000) glanceMs_ = ms; }
    void react(Mood mood, uint32_t now);
    void update(uint32_t now);
    void setActivity(Activity activity) { activity_ = activity; }
    Activity activity() const { return activity_; }
    void setHour(int hour);
    void light(int level);
    bool dark() const { return dark_; }
    void setTilt(int degrees);
    int tilt() const { return roll_; }
    bool arrival(bool present);
    void sound(int level, uint32_t now);
    void lookAt(int x, int y, uint32_t now);
    void touch(uint32_t now);
    void clearAttention();

    Pose pose(const Interaction& interaction, uint32_t now) const;

private:
    bool quiet() const;
    bool dim() const;

    Courtesy courtesy_ = Courtesy::Normal;
    Mood mood_ = Mood::Neutral;
    uint32_t moodAt_ = 0;
    uint32_t glanceMs_ = 2400;
    Activity activity_ = Activity::Idle;
    int hour_ = -1;
    int roll_ = 0;
    bool dark_ = false;
    bool present_ = false;
    bool tracking_ = false;
    int x_ = 0, y_ = 0;
    uint32_t targetAt_ = 0;
    bool startled_ = false;
    uint32_t soundAt_ = 0;
    uint32_t touchAt_ = 0;
    unsigned affection_ = 0;
};

}  // namespace robot
